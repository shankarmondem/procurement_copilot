"""
Structured data engine: registers PO spend, Invoice, and UNSPSC master data as
SQL tables in DuckDB and executes analyst questions against them.

Design choice: DuckDB over pandas-agent / raw pandas.
- Runs analytic SQL directly over CSVs with no ETL step and no separate DB server.
- SQL is the medium an LLM is best & safest at generating (constrained, auditable,
  EXPLAIN-able) versus arbitrary pandas code (arbitrary code execution risk).
- Scales past the 376K-row PO file without loading everything into memory chunk
  by chunk in Python.
"""
import re
from pathlib import Path

import duckdb

_GENAITEST_DIR = Path(__file__).resolve().parents[2] / "GenAITest"
PO_CSV = str(_GENAITEST_DIR / "Structured_Data" / "purchase_orders_2012_2015.csv")
INVOICE_CSV = str(_GENAITEST_DIR / "Structured_Data" / "Invoice_data.csv")
UNSPSC_XLSX = str(_GENAITEST_DIR / "KnowledgeBase" / "UNGM_UNSPSC_12-Apr-2026..xlsx")

SCHEMA_DOC = """
Table: purchase_orders  (California state procurement PO line items, FY2012-2015, purchases > $5,000)
  Creation_Date, Purchase_Date (dates)
  Fiscal_Year (e.g. '2013-2014')
  LPA_Number (contract vehicle reference)
  Purchase_Order_Number, Requisition_Number
  Acquisition_Type ('IT Goods'|'NON-IT Goods'|'IT Services'|'NON-IT Services')
  Sub_Acquisition_Type, Acquisition_Method (e.g. 'WSCA/Coop','Informal Competitive','Formal Competitive'), Sub_Acquisition_Method
  Department_Name (purchasing department)
  Supplier_Code, Supplier_Name, Supplier_Qualifications (e.g. 'SB'=Small Business,'DVBE'=Disabled Veteran Business Enterprise)
  Supplier_Zip_Code, CalCard ('YES'/'NO')
  Item_Name, Item_Description, Quantity, Unit_Price, Total_Price (numeric, $ stripped)
  Normalized_UNSPSC (8-digit code), Commodity_Title, Class, Class_Title, Family, Family_Title, Segment, Segment_Title
  Location

Table: invoices  (accounts-payable / settlement data)
  countryCode, customerID, PaperlessDate, invoiceNumber, InvoiceDate, DueDate,
  InvoiceAmount, Disputed ('Yes'/'No'), SettledDate, PaperlessBill ('Paper'/'Electronic'),
  DaysToSettle, DaysLate

Table: unspsc  (UNSPSC master hierarchy, ~13k rows)
  key, parent_key, code (2/4/6/8-digit UNSPSC code, or single-letter top segment), title
"""


def _clean_money(col):
    # Total_Price / Unit_Price arrive as "$1,234.50" strings
    return f"TRY_CAST(REPLACE(REPLACE({col}, '$', ''), ',', '') AS DOUBLE)"


def get_connection():
    con = duckdb.connect(database=":memory:")
    con.execute(f"""
        CREATE VIEW purchase_orders AS
        SELECT
            "Creation Date" AS Creation_Date,
            "Purchase Date" AS Purchase_Date,
            "Fiscal Year" AS Fiscal_Year,
            "LPA Number" AS LPA_Number,
            "Purchase Order Number" AS Purchase_Order_Number,
            "Requisition Number" AS Requisition_Number,
            "Acquisition Type" AS Acquisition_Type,
            "Sub-Acquisition Type" AS Sub_Acquisition_Type,
            "Acquisition Method" AS Acquisition_Method,
            "Sub-Acquisition Method" AS Sub_Acquisition_Method,
            "Department Name" AS Department_Name,
            "Supplier Code" AS Supplier_Code,
            "Supplier Name" AS Supplier_Name,
            "Supplier Qualifications" AS Supplier_Qualifications,
            "Supplier Zip Code" AS Supplier_Zip_Code,
            CalCard,
            "Item Name" AS Item_Name,
            "Item Description" AS Item_Description,
            TRY_CAST("Quantity" AS DOUBLE) AS Quantity,
            {_clean_money('"Unit Price"')} AS Unit_Price,
            {_clean_money('"Total Price"')} AS Total_Price,
            "Classification Codes" AS Classification_Codes,
            "Normalized UNSPSC" AS Normalized_UNSPSC,
            "Commodity Title" AS Commodity_Title,
            "Class" AS Class,
            "Class Title" AS Class_Title,
            "Family" AS Family,
            "Family Title" AS Family_Title,
            "Segment" AS Segment,
            "Segment Title" AS Segment_Title,
            "Location" AS Location
        FROM read_csv_auto('{PO_CSV}', ALL_VARCHAR=TRUE, ignore_errors=TRUE)
    """)
    con.execute(f"""
        CREATE VIEW invoices AS
        SELECT
            countryCode, customerID, PaperlessDate, invoiceNumber,
            InvoiceDate, DueDate,
            TRY_CAST(InvoiceAmount AS DOUBLE) AS InvoiceAmount,
            Disputed, SettledDate, PaperlessBill,
            TRY_CAST(DaysToSettle AS DOUBLE) AS DaysToSettle,
            TRY_CAST(DaysLate AS DOUBLE) AS DaysLate
        FROM read_csv_auto('{INVOICE_CSV}', ALL_VARCHAR=TRUE, ignore_errors=TRUE)
    """)
    con.execute(f"""
        CREATE VIEW unspsc AS
        SELECT "Key" AS key, "Parent key" AS parent_key, "Code" AS code, "Title" AS title
        FROM st_read('{UNSPSC_XLSX}')
    """) if False else None
    return con


def get_connection_with_unspsc():
    """xlsx isn't natively read by duckdb without the spatial/excel extension in
    this environment, so UNSPSC is loaded via pandas/openpyxl and registered."""
    import openpyxl
    con = get_connection()
    wb = openpyxl.load_workbook(UNSPSC_XLSX, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    header, data = rows[0], rows[1:]
    import pandas as pd
    df = pd.DataFrame(data, columns=["key", "parent_key", "code", "title"])
    con.register("unspsc", df)
    return con


_SAFE_SQL = re.compile(r"^\s*(WITH|SELECT)\b", re.IGNORECASE)


def run_sql(sql: str, con=None):
    """Execute a read-only analytic SQL query and return (columns, rows)."""
    if not _SAFE_SQL.match(sql):
        raise ValueError("Only read-only SELECT/WITH queries are permitted.")
    forbidden = ["INSERT", "UPDATE", "DELETE", "DROP", "ATTACH", "COPY", "PRAGMA", "CREATE", "ALTER"]
    if any(re.search(rf"\b{kw}\b", sql, re.IGNORECASE) for kw in forbidden):
        raise ValueError("Query contains a disallowed keyword; only SELECT is permitted.")
    con = con or get_connection_with_unspsc()
    result = con.execute(sql)
    cols = [d[0] for d in result.description]
    rows = result.fetchall()
    return cols, rows


if __name__ == "__main__":
    con = get_connection_with_unspsc()
    cols, rows = run_sql("SELECT COUNT(*) AS n FROM purchase_orders", con)
    print(cols, rows)
    cols, rows = run_sql("SELECT COUNT(*) AS n FROM unspsc", con)
    print(cols, rows)
    cols, rows = run_sql(
        "SELECT Segment_Title, SUM(Total_Price) AS spend FROM purchase_orders "
        "WHERE Total_Price IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 5", con)
    for r in rows:
        print(r)
