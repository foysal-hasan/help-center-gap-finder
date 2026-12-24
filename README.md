# Help center gap finder

See which help articles your customers' tickets ask for, and outline the missing ones.

![Topics of support tickets, with the articles that cover them and an outline for a missing one](docs/images/main.png)

The company in the picture is invented. Its outline was written by hand and sent through the real checks, because this
version has not been tried with the live model.

## What it does

For people who maintain a help center and want to know what to write next.

- Upload two CSV files: support tickets and help articles.
- Tickets are grouped into topics. Each topic is compared with every article and marked as missing, thin or covered.
- The list starts with the topics where most tickets find the least help.
- Open a topic to read its tickets and see which words the closest article lacks.
- Mark topics as planned, written or not needed. Two people cannot take the same topic without noticing.
- Let AI outline a missing article, and copy the outline as Markdown.
- Search the articles by words and by meaning.

## How it works

```
tickets.csv  ─► group by shared words ─► topics ─┐
                                                 ├─► share of the topic's words in each article ─► ranked list
articles.csv ─► words and embeddings ────────────┘
```

1. Tickets with similar words are joined into groups (TF-IDF and average-link clustering). Groups of one stay outside.
2. The most typical ticket names the topic. Its up to eight strongest words describe it.
3. For each article, the app computes the share of those words it uses. A single mention counts half. From 75% the
   topic counts as covered, from 35% as thin.
4. If no article reaches 35%, the closest one in meaning is checked. If it is close, the topic counts as thin, and the
   page says that only the meaning is similar.
5. The order is the number of tickets times the share that is not covered.

## Where AI is used, and how it is checked

Grouping, comparing and ranking use no language model. Similar meaning comes from a small embedding model on your own
server. If that fails, the app compares words only and says so.

Claude writes outlines, only when you ask. It sees up to 25 of the topic's tickets and the closest article. Afterwards
code checks that

- each customer question names a ticket of this topic and quotes words that are really in it, or the question is removed;
- numbers in the title, questions and sections occur in the tickets or the article, or the outline shows a warning.

An outline lists what a writer must cover and what to ask the product team. It can still miss a point or suggest a
wrong one. Without an API key everything else works.

Outlines have not been tried with live model output. The tests use prepared answers.

## Try it with the API

Create a key on the account page.

```sh
curl http://127.0.0.1:8000/api/v1/help-center-gap-finder/analyses/csv \
  -H "Authorization: Bearer $KEY" -F name=September -F tickets=@tickets.csv -F articles=@articles.csv
```
```json
{"id": "01a2a69a-334c-763f-aef1-69ffb757df14", "status": "working", "ticket_count": 21, "article_count": 4, ...}
```

A few seconds later:

```sh
curl "http://127.0.0.1:8000/api/v1/help-center-gap-finder/analyses/01a2a69a-334c-763f-aef1-69ffb757df14/topics?limit=2" \
  -H "Authorization: Bearer $KEY"
```
```json
[{"name": "Overnight parking", "terms": ["parking", "overnight", "e-bike"], "status": "missing", "coverage": 0.16,
  "similarity": 0.6, "score": 3.35, "ticket_count": 4, "article": {"id": "A-103", "title": "E-bike battery"},
  "absent": ["parking", "overnight"], "state": "open", ...},
 {"name": "Bike on the train", "terms": ["train", "bike", "ticket"], "status": "missing", "coverage": 0.0,
  "similarity": 0.61, "score": 3.0, "ticket_count": 3, "article": null, ...}]
```

## Limits

- English only. Words in other scripts are not recognised, so such tickets fit no topic.
- CSV in UTF-8 with commas. Tickets need a `subject` or `body` column, articles a `title` or `body` column; `id` is
  optional. Rows without text are left out.
- At most 2,000 tickets and 2,000 articles per analysis, and 5 MB for both files. Plans limit what is stored: 500,
  5,000 or 20,000 tickets and articles together.
- "Covered" means that an article uses the topic's words. It does not mean that the article answers the question, or
  that its answer is right. Read it before you close the topic.
- Tickets that ask the same thing in very different words land in different topics. One ticket belongs to one topic.
- The limits for grouping and coverage were chosen on small invented examples. Their quality on real tickets has not
  been measured.
- An analysis does not change after the upload. For new tickets, make a new one; states and outlines do not move over.
- The outline sees the first 1,500 characters of a ticket and the first 20,000 of the article.

## Data and privacy

- Stored: the tickets and articles you upload, topics, states with the person who set them, outlines, and the newest
  20 searches of each analysis. Everybody in your organization sees all of it. Other customers see none.
- Sent to Anthropic, only when you ask for an outline: up to 25 tickets of the topic with their ids, and the closest
  article. Personal details in tickets are not removed, so take them out of the export if they must not leave.
- Data stays until you delete the analysis, which removes all of the above. Backups keep deleted data for up to 14 days.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/help_center_gap_finder/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
