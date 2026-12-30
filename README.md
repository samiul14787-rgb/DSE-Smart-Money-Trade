# DSE Smart Money Trade Hub

A mobile-friendly DSE technical scanner dashboard with scheduled data collection.

## Setup
1. Repository Settings → Pages → Build and deployment → Source: **GitHub Actions**.
2. Run **Deploy DSE Smart Money Trade Hub** from Actions.
3. Run **DSE Daily Rotating Scan** manually for the first data batch.
4. The published site URL appears in the deployment workflow.

## Data integrity
StockChartBD public API is the intended source. The scanner records coverage and errors and never fills missing OHLCV with sample data. It refreshes a rotating batch of up to 100 symbols per run; 413-symbol same-day coverage is not promised due to the provider request quota. Check timestamp, coverage and errors before relying on data.

## Signal definitions
WATCH is a preliminary technical accumulation heuristic. CONFIRMED BUY requires all configured daily/weekly RSI, MFI, EMA trend, MACD histogram and RVOL rules. Score is rule pass percentage, not probability of profit. This is a technical screening aid, not investment advice.
