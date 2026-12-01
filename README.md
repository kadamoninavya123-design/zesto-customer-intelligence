# Zesto Review Insights

## Run
Requires Docker Compose. From this directory run `cp .env.example .env`, add one provider key (optional; the app starts without it), then `docker compose up --build`. UI: http://localhost:3000; API: http://localhost:8000/api/health. Ports can be changed with `API_PORT` and `WEB_PORT`. Django migrations run automatically on backend startup. The first import is a multipart CSV upload to `POST /api/import` with field `file`; classification continues in a background worker. Export with `GET /api/export/labels.csv` (returns 202 while processing).

## Product
Priya, the product manager, uses the dashboard to identify high-volume and negative customer topics, inspect the underlying reviews, and filter by city, platform, rating, or month. The additional feature is a monthly review-volume trend plus a basic evidence-linked “Ask the data” summary; it helps spot shifts and answer simple questions without inventing counts. Deliberately left out: authentication, real-time ingestion, advanced cohort analytics, and a production-grade conversational assistant.

## Architecture
PostgreSQL stores `Review` records and one-to-many `ReviewLabel` aspect records (unique per review/theme/sub-theme). `POST /api/import` validates and upserts CSV rows, then starts a daemon classification worker; `GET /api/dashboard` returns aggregates and drill-down evidence; `GET /api/export/labels.csv` exports the required four-column format; `POST /api/ask` computes counts from stored labels and returns evidence IDs. Classification runs outside the import request so large imports do not hold the request open. When configured, an OpenAI-compatible chat-completions endpoint is called in batches. Provider key names supported: `OPENAI_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`; `LLM_MODEL` and `LLM_BASE_URL` configure model and endpoint. Without a key, a local keyword/emergent-topic fallback is used and the UI explains this reduced mode. Never put real keys in `.env.example`.

## Evaluation
Import the supplied `data/reviews.csv`, wait until export returns 200, then run:
`curl -s http://localhost:8000/api/export/labels.csv -o my_labels.csv`
`python3 check_labels.py my_labels.csv`
On the supplied 300-review set, the built-in no-key fallback produced **theme precision 0.71, recall 0.71, F1 0.71**, and **sentiment accuracy 0.75** on 335 shared review-theme pairs (`check_labels.py`). These are fallback-only numbers; results with the configured evaluator LLM key will differ and should be rerun before submission. Two concrete fallback errors: `VAL-00001` was over-labeled as Delivery and Packaging because generic words such as “late” and “bag” triggered extra aspects; `VAL-00002` (“Plenty of food, more than I expected”) was named “Plenty More” instead of Food Quality / Portion Size. The starter pack's gold labels are used only by the checker; the app does not read them.

## AI tools
ChatGPT was used to help implement and review the application structure, API, UI, and documentation. No other AI coding tools were used.

## Next day
Add a durable job queue with retries and progress status, improve multilingual/aspect-level evaluation with a reviewed validation set, add pagination and date-range trend comparisons, and strengthen `/api/ask` with constrained query planning and tests.
