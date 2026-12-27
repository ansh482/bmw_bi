# BMW BI Dashboard

Ask a question about a CSV in plain English and get a dashboard with three charts.

## How it works

1. Upload a CSV. The app loads it into a local SQLite database.
2. Ask a question, such as "Show vehicle count and average price by model".
3. An AI model on Groq plans three charts and writes the SQL for each one.
4. The app runs the SQL and draws the charts.

It also suggests follow-up questions and can export the dashboard as a PDF.

**Built with:** Python, FastAPI, pandas, SQLite, Groq (`openai/gpt-oss-20b`) and Chart.js.

## Run it

Install the packages:

```bash
pip install -r requirements.txt
```

Get a key from https://console.groq.com/keys and set it in your terminal. Never write it in the code.

```bash
# Windows PowerShell
$env:GROQ_API_KEY="your_key_here"

# macOS or Linux
export GROQ_API_KEY="your_key_here"
```

Start the app:

```bash
uvicorn main:app --reload
```

Open http://localhost:8000 and upload `BMW_Inventory.csv` (1,000 vehicles), or any other CSV.

## Good to know

- Each question sends Groq your column names and some sample values, so don't upload private data.
- The app runs the SQL that the AI writes. Keep it on your own computer rather than hosting it publicly.
- This is a personal project. It isn't affiliated with BMW.
