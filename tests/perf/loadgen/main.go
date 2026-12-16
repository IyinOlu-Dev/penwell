// loadgen: a small HTTP load generator that records every request.
//
// Two modes:
//   closed  - C workers, each sends its next request as soon as the last one returns.
//   open    - requests arrive as a Poisson process at -rate req/s (exponential gaps),
//             whether or not earlier ones have finished. Latency is measured from the
//             scheduled arrival time, so a slow server cannot hide queueing delay
//             ("coordinated omission").
//
// Output: one CSV row per request: start_ms,latency_ms,status,name,bytes,error
package main

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math/rand"
	"net"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

type Request struct {
	Name   string `json:"name"`
	Method string `json:"method"`
	Path   string `json:"path"` // may contain {post}, {own_post}, {user_id}, {username}, {uniq}, {offset}
	Body   string `json:"body"` // may contain the same placeholders
	Auth   bool   `json:"auth"`
	Weight int    `json:"weight"`
}

type Scenario struct {
	Requests []Request `json:"requests"`
	Posts    []string  `json:"posts"`  // published post ids
	Users    []User    `json:"users"`
}

type User struct {
	ID       string   `json:"id"`
	Username string   `json:"username"`
	Token    string   `json:"token"`
	OwnPosts []string `json:"own_posts"`
}

type result struct {
	start   time.Duration
	latency time.Duration
	status  int
	name    string
	bytes   int64
	err     string
}

var uniq atomic.Int64

func fill(s string, rng *rand.Rand, sc *Scenario, u *User) string {
	if strings.Contains(s, "{post}") {
		s = strings.ReplaceAll(s, "{post}", sc.Posts[rng.Intn(len(sc.Posts))])
	}
	if strings.Contains(s, "{own_post}") && u != nil && len(u.OwnPosts) > 0 {
		s = strings.ReplaceAll(s, "{own_post}", u.OwnPosts[rng.Intn(len(u.OwnPosts))])
	}
	if strings.Contains(s, "{user_id}") && u != nil {
		s = strings.ReplaceAll(s, "{user_id}", u.ID)
	}
	if strings.Contains(s, "{username}") && u != nil {
		s = strings.ReplaceAll(s, "{username}", u.Username)
	}
	if strings.Contains(s, "{uniq}") {
		s = strings.ReplaceAll(s, "{uniq}", fmt.Sprintf("%d%04d", time.Now().UnixNano()%1e9, uniq.Add(1)))
	}
	if strings.Contains(s, "{offset}") {
		s = strings.ReplaceAll(s, "{offset}", strconv.Itoa(10*rng.Intn(20)))
	}
	return s
}

func main() {
	base := flag.String("url", "http://127.0.0.1:8000", "base URL")
	mode := flag.String("mode", "closed", "closed or open")
	conc := flag.Int("c", 16, "workers (closed mode)")
	rate := flag.Float64("rate", 100, "mean arrivals per second (open mode)")
	dur := flag.Duration("d", 20*time.Second, "measured duration")
	warm := flag.Duration("warmup", 3*time.Second, "warm-up, not recorded")
	scen := flag.String("scenario", "", "scenario JSON")
	only := flag.String("only", "", "use only the request with this name")
	out := flag.String("out", "results.csv", "CSV output")
	seed := flag.Int64("seed", 1, "random seed")
	maxInflight := flag.Int("max-inflight", 4000, "open mode: cap on requests in flight")
	timeout := flag.Duration("timeout", 30*time.Second, "per-request timeout")
	flag.Parse()

	raw, err := os.ReadFile(*scen)
	if err != nil {
		panic(err)
	}
	var sc Scenario
	if err := json.Unmarshal(raw, &sc); err != nil {
		panic(err)
	}
	var reqs []Request
	for _, r := range sc.Requests {
		if *only == "" || r.Name == *only {
			if r.Weight == 0 {
				r.Weight = 1
			}
			reqs = append(reqs, r)
		}
	}
	if len(reqs) == 0 {
		panic("no requests selected")
	}
	totalW := 0
	for _, r := range reqs {
		totalW += r.Weight
	}

	tr := &http.Transport{
		MaxIdleConns:        10000,
		MaxIdleConnsPerHost: 10000,
		MaxConnsPerHost:     0,
		IdleConnTimeout:     90 * time.Second,
		DialContext:         (&net.Dialer{Timeout: 5 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
	}
	client := &http.Client{Transport: tr, Timeout: *timeout}

	pick := func(rng *rand.Rand) Request {
		x := rng.Intn(totalW)
		for _, r := range reqs {
			if x < r.Weight {
				return r
			}
			x -= r.Weight
		}
		return reqs[len(reqs)-1]
	}

	do := func(rng *rand.Rand) (int, int64, string, string) {
		r := pick(rng)
		var u *User
		if len(sc.Users) > 0 {
			u = &sc.Users[rng.Intn(len(sc.Users))]
		}
		var body io.Reader
		if r.Body != "" {
			body = bytes.NewBufferString(fill(r.Body, rng, &sc, u))
		}
		req, _ := http.NewRequest(r.Method, *base+fill(r.Path, rng, &sc, u), body)
		if r.Body != "" {
			req.Header.Set("Content-Type", "application/json")
		}
		if r.Auth && u != nil {
			req.Header.Set("Authorization", "Bearer "+u.Token)
		}
		resp, err := client.Do(req)
		if err != nil {
			return 0, 0, r.Name, err.Error()
		}
		n, _ := io.Copy(io.Discard, resp.Body)
		resp.Body.Close()
		return resp.StatusCode, n, r.Name, ""
	}

	var mu sync.Mutex
	results := make([]result, 0, 1<<16)
	var t0 time.Time
	record := func(start, end time.Time, st int, n int64, name, e string) {
		if start.Before(t0) {
			return // warm-up
		}
		mu.Lock()
		results = append(results, result{start.Sub(t0), end.Sub(start), st, name, n, e})
		mu.Unlock()
	}

	begin := time.Now()
	t0 = begin.Add(*warm)
	stop := t0.Add(*dur)
	var dropped atomic.Int64

	if *mode == "closed" {
		var wg sync.WaitGroup
		for w := 0; w < *conc; w++ {
			wg.Add(1)
			go func(w int) {
				defer wg.Done()
				rng := rand.New(rand.NewSource(*seed*1000 + int64(w)))
				for time.Now().Before(stop) {
					s := time.Now()
					st, n, name, e := do(rng)
					record(s, time.Now(), st, n, name, e)
				}
			}(w)
		}
		wg.Wait()
	} else {
		var wg sync.WaitGroup
		var inflight atomic.Int64
		rng := rand.New(rand.NewSource(*seed))
		next := begin
		for next.Before(stop) {
			// exponential inter-arrival time with mean 1/rate seconds
			gap := time.Duration(rng.ExpFloat64() / *rate * float64(time.Second))
			next = next.Add(gap)
			if d := time.Until(next); d > 0 {
				time.Sleep(d)
			}
			if inflight.Load() >= int64(*maxInflight) {
				dropped.Add(1)
				continue
			}
			scheduled := next
			inflight.Add(1)
			wg.Add(1)
			r2 := rand.New(rand.NewSource(rng.Int63()))
			go func() {
				defer wg.Done()
				defer inflight.Add(-1)
				st, n, name, e := do(r2)
				record(scheduled, time.Now(), st, n, name, e)
			}()
		}
		wg.Wait()
	}

	f, err := os.Create(*out)
	if err != nil {
		panic(err)
	}
	w := csv.NewWriter(f)
	w.Write([]string{"start_ms", "latency_ms", "status", "name", "bytes", "error"})
	for _, r := range results {
		w.Write([]string{
			strconv.FormatFloat(float64(r.start.Nanoseconds())/1e6, 'f', 3, 64),
			strconv.FormatFloat(float64(r.latency.Nanoseconds())/1e6, 'f', 4, 64),
			strconv.Itoa(r.status), r.name, strconv.FormatInt(r.bytes, 10), r.err,
		})
	}
	w.Flush()
	f.Close()
	fmt.Fprintf(os.Stderr, "mode=%s requests=%d dropped=%d duration=%s\n", *mode, len(results), dropped.Load(), *dur)
}
