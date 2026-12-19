# --- diagnostics bootstrap: install crash/exception logging before app code ---
import os as _diag_os
import sys as _diag_sys

_diag_dir = _diag_os.path.dirname(_diag_os.path.abspath(__file__))
if _diag_dir not in _diag_sys.path:
    _diag_sys.path.insert(0, _diag_dir)
import app_diagnostics  # noqa: E402

app_diagnostics.install_diagnostics()
# --- end diagnostics bootstrap ---

import streamlit as st
import psycopg
import os
import re
from databricks import sdk
from psycopg import sql
from psycopg_pool import ConnectionPool

MAX_EXP_LENGTH = 500
MARKDOWN_SPECIAL_CHARS = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~:$])")


def escape_markdown(text):
    """Backslash-escape markdown syntax so stored text renders literally (no links, images or formatting)."""
    return MARKDOWN_SPECIAL_CHARS.sub(r"\\\1", text)


# Database connection setup
workspace_client = sdk.WorkspaceClient()
endpoint = os.getenv("PGENDPOINT", "")
connection_pool = None


class OAuthConnection(psycopg.Connection):
    """Connection subclass that auto-refreshes OAuth credentials."""

    @classmethod
    def connect(cls, conninfo="", **kwargs):
        credential = workspace_client.postgres.generate_database_credential(
            endpoint=endpoint
        )
        kwargs["password"] = credential.token
        return super().connect(conninfo, **kwargs)


def get_connection_pool():
    """Get or create the connection pool."""
    global connection_pool
    if connection_pool is None:
        conn_string = (
            f"dbname={os.getenv('PGDATABASE')} "
            f"user={os.getenv('PGUSER')} "
            f"host={os.getenv('PGHOST')} "
            f"port={os.getenv('PGPORT')} "
            f"sslmode={os.getenv('PGSSLMODE', 'require')} "
            f"application_name={os.getenv('PGAPPNAME')}"
        )
        connection_pool = ConnectionPool(
            conn_string, connection_class=OAuthConnection, min_size=2, max_size=10
        )
    return connection_pool


def get_connection():
    """Get a connection from the pool."""
    return get_connection_pool().connection()


def get_schema_name():
    """Get the schema name in the format {PGAPPNAME}_schema_{PGUSER}."""
    pgappname = os.getenv("PGAPPNAME", "my_app")
    pguser = os.getenv("PGUSER", "").replace('-', '')
    return f"{pgappname}_schema_{pguser}"


def schema_sql(query):
    """Compose a query, filling {schema} with the app's schema name quoted as a SQL identifier."""
    return sql.SQL(query).format(schema=sql.Identifier(get_schema_name()))


def init_database():
    """Initialize database schema and table."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("CREATE SCHEMA IF NOT EXISTS {schema}"))
            cur.execute(schema_sql("""
                CREATE TABLE IF NOT EXISTS {schema}.expenses (
                    id SERIAL PRIMARY KEY,
                    exp_date DATE NOT NULL,
                    expense_detail TEXT NOT NULL,
                    amount NUMERIC(10, 2) NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """))
            conn.commit()
            return True


def add_expense(expense_detail, exp_date, amount):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("INSERT INTO {schema}.expenses (expense_detail, exp_date, amount) VALUES (%s, %s, %s)"), (expense_detail.strip(), exp_date, amount))
            conn.commit()


def get_expenses():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("SELECT id as exp_id, exp_date, expense_detail, amount, created_at FROM {schema}.expenses ORDER BY created_at DESC"))
            return cur.fetchall()

def get_total_expenses():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("SELECT SUM(amount) as total_amount FROM {schema}.expenses"))
            return cur.fetchone()[0] or 0

#def toggle_todo(todo_id):
#    with get_connection() as conn:
#        with conn.cursor() as cur:
#            cur.execute(schema_sql("UPDATE {schema}.todos SET completed = NOT completed WHERE id = %s"), (todo_id,))
#            conn.commit()


def delete_expense(exp_id):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("DELETE FROM {schema}.expenses WHERE id = %s"), (exp_id,))
            conn.commit()

@st.fragment
def display_expenses():
    st.subheader("Your Expenses")

    expenses = get_expenses()
    total_expenses = get_total_expenses()

    if not expenses:
        st.info("No expenses yet! Add one above to get started.")
    else:
        for exp_id, exp_date, expense_detail, amount, created_at in expenses:
            col1, col2, col3, col4 = st.columns([0.2, 0.5, 0.2, 0.1])

            with col1:
                st.markdown(f"**{exp_date.strftime('%Y-%m-%d')}**")

            with col2:
                st.markdown(escape_markdown(expense_detail))
                st.caption(f"Created: {created_at.strftime('%Y-%m-%d %H:%M')}")

            with col3:
                st.markdown(f"**INR {amount:.2f}**")

            with col4:
                if st.button("Delete", key=f"delete_{exp_id}"):
                    delete_expense(exp_id)
                    st.rerun(scope="fragment")
        for total_amount in total_expenses:
                    col1, col2, col3, col4 = st.columns([0.2, 0.5, 0.2, 0.1])
        
                    with col1:
                        st.markdown(f"")
        
                    with col2:
                        st.markdown(f"**Total Expenses:**")
        
                    with col3:
                        st.markdown(f"**INR {total_amount:.2f}**")
        
                    with col4:
                        st.markdown(f"")


# Streamlit UI
def main():
    st.set_page_config(
        page_title="Expense Tracking App",
        layout="wide"
    )

    st.title("Expense Tracking App")
    st.markdown("---")

    # Initialize database
    if not init_database():
        st.stop()

    # Add new Expense section
    st.subheader("Add New Expense")
    with st.form("add_expense_form", clear_on_submit=True):
        col1, col2, col3, col4 = st.columns([0.2, 0.5, 0.1, 0.2], vertical_alignment="bottom")

        with col1:
            new_exp_date = st.date_input("Expense Date")
        with col2:
            new_expense_detail = st.text_input("Enter a new expense:", placeholder="What did you spend money on?", max_chars=MAX_EXP_LENGTH)
        with col3:
            new_amount = st.number_input("Amount", min_value=0.01, format="%.2f")
        with col4:
            submitted = st.form_submit_button("Add Expense", type="primary", use_container_width=True)

        if submitted and new_expense_detail.strip():
            if len(new_expense_detail.strip()) > MAX_EXP_LENGTH:
                st.error(f"Expenses can be at most {MAX_EXP_LENGTH} characters.")
            elif add_expense(new_expense_detail.strip(), new_exp_date, new_amount):
                st.success("Expense added successfully!")

    st.markdown("---")

    display_expenses()

if __name__ == "__main__":
    main()
