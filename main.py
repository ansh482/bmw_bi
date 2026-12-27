import os, io, json, sqlite3, re
import numpy as np
import pandas as pd
from groq import Groq

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import List

app = FastAPI(title="BMW BI Dashboard")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
groq_client = Groq(api_key=GROQ_API_KEY)
DB_PATH = "data.db"

class SafeEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, (np.integer,)): return int(obj)
        if isinstance(obj, (np.floating,)): return float(obj)
        if isinstance(obj, np.ndarray): return obj.tolist()
        try:
            if pd.isna(obj): return None
        except: pass
        return super().default(obj)

def safe_json(obj):
    return json.loads(json.dumps(obj, cls=SafeEncoder))

def get_schema():
    if not os.path.exists(DB_PATH): return {}
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]
    schema = {}
    for tbl in tables:
        cur.execute(f'PRAGMA table_info("{tbl}")')
        cols = cur.fetchall()
        cur.execute(f'SELECT COUNT(*) FROM "{tbl}"')
        count = cur.fetchone()[0]
        col_names = [c[1] for c in cols]
        cur.execute(f'SELECT * FROM "{tbl}" LIMIT 5')
        rows = cur.fetchall()
        schema[tbl] = {"columns":[{"name":c[1],"type":c[2]} for c in cols],"row_count":count,"sample":[dict(zip(col_names,r)) for r in rows]}
    conn.close()
    return schema

def schema_to_text(schema):
    lines = []
    for tbl, info in schema.items():
        lines.append(f"Table: `{tbl}` ({info['row_count']:,} rows)")
        for col in info["columns"]:
            lines.append(f"  - {col['name']} ({col['type']})")
        if info.get("sample"):
            col_vals = {}
            for row in info["sample"]:
                for k, v in row.items():
                    if v is not None: col_vals.setdefault(k, set()).add(str(v))
            for col_name, vals in col_vals.items():
                lines.append(f"    {col_name} examples: {', '.join(list(vals)[:5])}")
    return "\n".join(lines)

def run_sql(sql):
    conn = sqlite3.connect(DB_PATH)
    try: df = pd.read_sql_query(sql, conn)
    finally: conn.close()
    return df

def find_header_row(df):
    """Find the row index that looks like a real header (most non-null string values)"""
    for i in range(min(10, len(df))):
        row = df.iloc[i]
        str_count = sum(1 for v in row if isinstance(v, str) and len(str(v).strip()) > 0)
        if str_count >= len(df.columns) * 0.6:
            return i
    return 0

def read_file(contents, filename):
    fname = filename.lower()
    if fname.endswith(".xlsx") or fname.endswith(".xls"):
        # First read without header to detect header row
        df_raw = pd.read_excel(io.BytesIO(contents), engine="openpyxl", header=None)
        header_row = find_header_row(df_raw)
        df = pd.read_excel(io.BytesIO(contents), engine="openpyxl", header=header_row)
        # Drop completely empty rows and columns
        df = df.dropna(how="all").dropna(axis=1, how="all")
        return df
    elif fname.endswith(".csv"):
        for enc in ["utf-8", "utf-8-sig", "latin-1", "cp1252"]:
            try:
                df_raw = pd.read_csv(io.BytesIO(contents), encoding=enc, header=None)
                header_row = find_header_row(df_raw)
                df = pd.read_csv(io.BytesIO(contents), encoding=enc, header=header_row)
                df = df.dropna(how="all").dropna(axis=1, how="all")
                return df
            except: continue
        raise ValueError("Could not read CSV.")
    else:
        raise ValueError("Only CSV or Excel files supported.")

class Message(BaseModel):
    role: str
    content: str

class QueryRequest(BaseModel):
    query: str
    history: List[Message] = []

SYSTEM = """You are a Business Intelligence AI. Given ONE user query, generate EXACTLY 3 chart specifications forming a complete dashboard.

RULES:
- Use ONLY columns that exist in the schema. Do NOT invent column names.
- Each chart answers a different angle of the question
- Use diverse chart types (bar+pie+kpi, not three bars)
- Valid SQLite syntax, use double-quotes for column names
- Always ORDER BY and LIMIT every query

CHART TYPES: bar(LIMIT 15), line(LIMIT 24), pie(LIMIT 6), doughnut(LIMIT 6), scatter(LIMIT 150), table(LIMIT 10), kpi(single aggregate)

Return ONLY valid JSON (no markdown, no explanation):
{"dashboard_title":"...","charts":[{"sql":"SELECT...","chart":"bar","title":"...","x_axis":"col","y_axis":"col","x_label":"...","y_label":"...","insight":"1 sentence insight"},{"sql":"SELECT...","chart":"pie","title":"...","x_axis":"col","y_axis":"col","x_label":"","y_label":"","insight":"1 sentence insight"},{"sql":"SELECT...","chart":"kpi","title":"...","x_axis":"col","y_axis":null,"x_label":"","y_label":"","insight":"1 sentence insight"}],"follow_up":["Q1?","Q2?","Q3?"],"error":null}

If cannot answer: {"error":"Cannot answer: reason","charts":[],"follow_up":[]}"""

@app.get("/")
async def root(): return FileResponse("index.html")

@app.get("/api/health")
async def health():
    schema = get_schema()
    return {"status":"ok","has_data":len(schema)>0,"tables":{t:i["row_count"] for t,i in schema.items()}}

@app.get("/api/schema")
async def api_schema(): return get_schema()

@app.post("/api/upload")
async def upload_file(file: UploadFile = File(...)):
    fname = file.filename.lower()
    if not (fname.endswith(".csv") or fname.endswith(".xlsx") or fname.endswith(".xls")):
        raise HTTPException(400, "Only CSV or Excel files supported.")
    contents = await file.read()
    try: df = read_file(contents, file.filename)
    except Exception as e: raise HTTPException(400, f"Could not parse file: {e}")
    base = os.path.splitext(file.filename)[0]
    table_name = re.sub(r'[^a-zA-Z0-9]', '_', base).strip('_').lower()
    if not table_name or table_name[0].isdigit(): table_name = "t_" + table_name
    df.columns = [str(c).strip() for c in df.columns]
    conn = sqlite3.connect(DB_PATH)
    df.to_sql(table_name, conn, if_exists="replace", index=False)
    conn.close()
    schema = get_schema()
    return {"success":True,"table":table_name,"columns":schema[table_name]["columns"],"row_count":len(df),"schema":schema}

@app.post("/api/dashboard")
async def generate_dashboard(req: QueryRequest):
    schema = get_schema()
    if not schema: raise HTTPException(400, "No data loaded. Upload a file first.")
    schema_text = schema_to_text(schema)
    history_text = "\n".join([f"{m.role.upper()}: {m.content}" for m in req.history[-8:]]) or "None"
    user_msg = f"DATABASE SCHEMA:\n{schema_text}\n\nHISTORY:\n{history_text}\n\nUSER QUERY: {req.query}"
    try:
        response = groq_client.chat.completions.create(
            model="openai/gpt-oss-20b",
            messages=[
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": user_msg}
            ],
            temperature=0.1,
            max_completion_tokens=4000,
            reasoning_effort="low"
        )
        raw = response.choices[0].message.content.strip()
    except Exception as e: raise HTTPException(500, f"AI error: {e}")
    raw = re.sub(r'```json\s*','',raw); raw = re.sub(r'```\s*','',raw).strip()
    try: spec = json.loads(raw)
    except:
        match = re.search(r'\{.*\}', raw, re.DOTALL)
        if match:
            try: spec = json.loads(match.group())
            except: raise HTTPException(500,"Could not parse AI response.")
        else: raise HTTPException(500,"No JSON in AI response.")
    if spec.get("error"): return {"error":spec["error"],"charts":[],"follow_up":[]}
    results = []
    for cs in spec.get("charts",[]):
        sql = cs.get("sql",""); ctype = cs.get("chart","bar")
        try: df = run_sql(sql)
        except Exception as e: results.append({"error":f"SQL error: {e}","spec":cs}); continue
        if df.empty: results.append({"error":"No data returned","spec":cs}); continue
        cols = df.columns.tolist()
        if ctype=="kpi": cdata={"type":"kpi","value":safe_json(df.iloc[0,0]),"label":cols[0]}
        elif ctype=="scatter": cdata={"type":"scatter","points":[{"x":safe_json(r.iloc[0]),"y":safe_json(r.iloc[1])} for _,r in df.iterrows()],"x_col":cols[0],"y_col":cols[1] if len(cols)>1 else cols[0]}
        elif ctype=="table": cdata={"type":"table","columns":cols,"rows":safe_json(df.head(10).values.tolist())}
        else: cdata={"type":ctype,"labels":[str(v) for v in df.iloc[:,0].tolist()],"values":safe_json(df.iloc[:,1].tolist() if len(cols)>1 else df.iloc[:,0].tolist())}
        results.append({"spec":cs,"data":cdata,"sql":sql,"rows":len(df)})
    return {"dashboard_title":spec.get("dashboard_title",req.query),"charts":results,"follow_up":spec.get("follow_up",[]),"query":req.query}
