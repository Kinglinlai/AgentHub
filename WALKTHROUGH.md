# AgentHub | 90-second walkthrough

Open the [standalone case study](reports/v2/AgentHub.html) in a browser. It works offline. The first panel lets you change the simulated workload. Use the four sections below for a screen share.

### 0–25 seconds · Routing

Start at **10 requests/s**. Change the scenario to **20 requests/s** before moving on.

> If I can upgrade only 30% of requests, where is the extra cost worth it? I estimate each model’s chance of answering correctly in the time left after queueing. On recorded outcomes with simulated arrivals, this raised on-time correctness from 48.50% to 58.12% versus least-loaded routing. Double the arrival rate and the router still wins, but fewer than 30% of answers arrive correct and on time.

### 25–43 seconds · Models

Point to **3,440 credits** on the spending chart, then the four- and eight-candidate rows.

> The original held-out test showed a smaller improvement of 1.36 points over prompt length at equal spend. On validation, four models tied eight. Having a better standard-price option helped more than adding more premium models.

### 43–66 seconds · Broker

Show the **80/s** rows in the table. The curve beside it is one fresh sweep.

> I tested the broker separately on real HTTP requests to local arithmetic workers. SQLite was scanning old attempts on every expiry check. Indexing active work cut median broker CPU time by 53% at 40 tasks per second. At 80, one of the first five trials missed the backlog target.

### 66–90 seconds · Recovery

Point to the colored section after timeout on the worker timeline.

> A client timeout doesn’t mean the worker is free. I held that slot until cancellation was confirmed and tested crashes while work was outstanding. All charges reconciled. Fourteen of 36 pre-crash sort attempts still timed out on the indexed service. That’s the distinction between preserving state and meeting a deadline.

## Live demonstration without benchmark downloads

From the extracted checkout on Windows with Python 3.12, use the standard library only.

```powershell
Push-Location src
python -m agenthub fixture
Pop-Location
```

Point to requests **0 and 4**. Request 0 times out at 502 ms, but its worker cannot start request 4 until 602 ms. The last lines check that the SQLite trace matches the offline scheduler and that spending stayed within 16 credits. This synthetic example illustrates the mechanism. The benchmark claims come from the separate measurements above.

With the [project environment](README.md) installed, use `python -m agenthub fixture` from the checkout root. With the development cache prepared, run `python -m agenthub demo --offline` to see a real broker crash, two recovered attempts and 40 cached routing checks. This original demo has a longer 20 s task deadline. It stops only its own child processes.

[Résumé bullets](career/RESUME.md) · [Interview questions](career/INTERVIEW.md) · [Rebuild evidence](reports/v2/WEEK8.md) · [Original two-model examples](reports/AgentHub.html)
