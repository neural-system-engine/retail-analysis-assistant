# Retail Data Analysis Chat Assistant

A CLI prototype for an executive to ask retail analysis questions, compare results, save a report, and delete owned reports through a strict confirmation step. The default configuration is fully offline: a deterministic planner and five synthetic order items. BigQuery and Gemini are independently selectable.

The production design and requirement mapping are in [docs/architecture.md](docs/architecture.md). The build sequence is in [docs/implementation-plan.md](docs/implementation-plan.md). Definitions and current limits are in [docs/assumptions.md](docs/assumptions.md); the test approach is in [docs/evaluation.md](docs/evaluation.md).

## 1. Run the offline demo on Windows

1. Install **Python 3.10 or newer** from [python.org/downloads](https://www.python.org/downloads/). On the installer screen, check **Add python.exe to PATH**, then click **Install Now**. Open a fresh PowerShell window from the Start menu and run `py --version`.
2. Download or clone this repository. In File Explorer, open the project folder, click the address bar, type `powershell`, and press Enter. The prompt should show this folder.
3. Create the virtual environment and install the pinned dependencies:

   ```powershell
   py -3 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

4. Make a local configuration file:

   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```

   Keep `LLM_BACKEND=mock` and `DATA_BACKEND=fixture`. Save and close Notepad. The `.env` file is ignored by Git.
5. Create the two demo accounts:

   ```powershell
   .\.venv\Scripts\python.exe -m retail_agent init-demo-users
   ```

   At each prompt, enter and repeat a password of at least 12 characters. The password is hidden as you type. `ops_men` can analyze Men products; `ops_women` can analyze Women products. Running this command again resets these demo passwords.
6. Start the CLI:

   ```powershell
   .\.venv\Scripts\python.exe -m retail_agent chat
   ```

   Sign in as `ops_men` with the password from step 5. Try `What is revenue in Q1 2026?`. The synthetic answer is **$150.00** as of the current UTC time. Try `Create a Q1 2026 sales report`, then `/reports`. To test the confirmation flow, type `Delete all reports we made in this conversation`; read the preview and type the exact `DELETE <token>` shown. `/help` lists commands; `/exit` quits.
7. Run the automated tests:

   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   ```

The fixture contains a returned item and a future-dated item so the offline run also exercises those exclusions. Numbers in fixture mode are illustrative.

## 2. Use live BigQuery with the mock planner

This mode needs Google Cloud access but **does not call Gemini**. It is the intended next step when a Gemini key gets a 403 free-tier error.

1. In a browser, open [Google Cloud Console](https://console.cloud.google.com/). Sign in. At the top, click the **project selector** (the current project name), then select the project that will run the queries. If you need a project, click **New Project**, enter a name, click **Create**, and select it when creation finishes. Copy its **Project ID** from the project selector or dashboard. You need permission to create BigQuery jobs in this project; [BigQuery Job User](https://docs.cloud.google.com/bigquery/docs/access-control) is the least-privilege predefined role for that.
2. In the same browser, open the [BigQuery API page](https://console.cloud.google.com/apis/library/bigquery.googleapis.com). Check the project selector at the top. Click **Enable** if that button appears. If it says **Manage**, the API is already enabled.
3. If Google Cloud CLI is not installed, open the [Windows installer instructions](https://docs.cloud.google.com/sdk/docs/downloads-interactive) in the browser, click **Download the Google Cloud CLI installer**, open the downloaded installer, and follow its prompts. Leave its option to configure the installation selected. Open a new PowerShell window after installation.
4. In PowerShell, sign in and select the same project:

   ```powershell
   gcloud init
   gcloud config set project YOUR_PROJECT_ID
   gcloud auth application-default login
   ```

   `gcloud init` and `application-default login` each open a browser sign-in/consent flow. Follow the browser prompts and return to PowerShell when they finish. The last command creates local Application Default Credentials for the Python BigQuery client; a Gemini API key does **not** replace this step. See Google's [ADC guide](https://docs.cloud.google.com/docs/authentication/set-up-adc-local-dev-environment).
5. Open `.env` with `notepad .env` and set:

   ```dotenv
   LLM_BACKEND=mock
   DATA_BACKEND=bigquery
   GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID
   ```

   Keep the other settings. Save and close Notepad.
6. From the repository folder, run the read-only smoke check, then the chat:

   ```powershell
   .\.venv\Scripts\python.exe -m scripts.smoke_bigquery
   .\.venv\Scripts\python.exe -m retail_agent chat
   ```

   The smoke check runs four department-scoped aggregate queries against `bigquery-public-data.thelook_ecommerce`. Each query is dry-run first, capped by `BIGQUERY_MAX_BYTES_BILLED`, limited to 100 rows, and uses the `US` location. The [public dataset documentation](https://docs.cloud.google.com/bigquery/public-data) explains query charges and the current free usage allowance; check your project's billing settings before running live queries.

If you see `Project was not passed`, set `GOOGLE_CLOUD_PROJECT` in `.env`. For `bigquery.jobs.create` errors, ask the project administrator for BigQuery Job User on that project. For authentication errors, repeat `gcloud auth application-default login`. Changing the BigQuery project does not change Gemini API free-tier eligibility.

## 3. Enable Gemini later

When you have an API key on an [eligible AI Studio project](https://aistudio.google.com/billing), open `.env` and set `LLM_BACKEND=gemini`, `GEMINI_API_KEY=...`, and `GEMINI_MODEL=gemini-3.8-flash` (or another model available to that project). Leave `DATA_BACKEND=fixture` to test only the model connection; switch to `bigquery` after that if desired. Run `python -m retail_agent chat` through the virtual environment as above. The key is read through `GEMINI_API_KEY` and passed explicitly to the Google Gen AI client. No key is embedded in code or example files.


## Example questions and behavior

- `What data is available?`
- `Compare revenue in states CA and NY in Q1 2026` (state codes are mapped to dataset names)
- `Why do products "Classic Tee" and "Trail Jacket" perform differently in Q1 2026?` (fixture mode)
- `Who are the top customers in Q1 2026?` (anonymous ranks and spend only)
- `Create a Q1 2026 sales report`
- `Delete all reports mentioning Q1`
- `Why did churn spike last month?` (asks for a churn definition)

The mock planner supports a bounded question vocabulary; Gemini mode is intended for broader natural phrasing. Both modes use the same audited SQL compiler. Descriptive comparisons never claim a proven cause.

## Project layout

| Path | Responsibility |
| --- | --- |
| `retail_agent/cli.py` | CLI, login, configuration, confirmation prompt |
| `retail_agent/agent.py` | LangGraph analysis and deletion workflow |
| `retail_agent/planner.py` | Mock and Gemini plan adapters, intent guard |
| `retail_agent/sql.py` | Static SQL templates, filters, authorization and date checks |
| `bq_client.py` | Read-only BigQuery execution, dry-run, cost and row limits |
| `retail_agent/fixture.py` | Synthetic offline dataset and query runner |
| `retail_agent/store.py` | SQLite demo accounts and owner-scoped reports |
| `retail_agent/telemetry.py` | Content-free JSONL event log |

Local reports, password hashes, and logs live under `.local/` by default and are ignored by Git. The prototype uses local SQLite and in-memory graph checkpoints; see the architecture document for production identity, storage, audit, and Golden Knowledge design.
