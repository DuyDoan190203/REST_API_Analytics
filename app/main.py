from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import os
import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv

# Load .env file FIRST
load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL not set in environment variables!")

app = FastAPI(title="Clothing Store API")


def get_conn():
    return psycopg.connect(DATABASE_URL, autocommit=True, row_factory=dict_row)

@app.get("/")
def get_root():
    return {"msg": "Clothing Store v0.1"}

# GET /categories 
@app.get("/categories")
def get_categories():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT category_id, name FROM categories ORDER BY category_id;")
        return cur.fetchall()

# GET /categories/{id}
@app.get("/categories/{category_id}")
def get_category(category_id: int):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT category_id, name FROM categories WHERE category_id = %s;", (category_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Category not found")
        return row

# POST /categories
@app.post("/categories", status_code=201)
def create_category(data: dict):
    name = data.get("name")
    if not name:
        raise HTTPException(status_code=400, detail="Missing 'name'")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO categories (name) VALUES (%s) RETURNING category_id, name;", (name,))
        return cur.fetchone()



# GET /products
@app.get("/products")
def get_products():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT 
                p.product_id,
                p.name AS product_name,
                c.name AS category_name,
                p.price,
                p.stock
            FROM products p
            JOIN categories c ON p.category_id = c.category_id
            ORDER BY p.product_id;
        """)
        return cur.fetchall()

# Model for order items 
class OrderItem(BaseModel):
    product_id: int
    quantity: int

class OrderCreate(BaseModel):
    customer_id: int
    items: list[OrderItem]

@app.post("/orders", status_code=201)
def create_order(order: OrderCreate):
    with get_conn() as conn, conn.cursor() as cur:
        try:
            # Start transaction
            cur.execute("BEGIN;")

            # Create order header
            cur.execute(
                "INSERT INTO orders (customer_id) VALUES (%s) RETURNING order_id;",
                (order.customer_id,)
            )
            order_id = cur.fetchone()["order_id"]

            order_details = []
            for item in order.items:
                # Lock row and check stock
                cur.execute(
                    "SELECT price, stock FROM products WHERE product_id = %s FOR UPDATE;",
                    (item.product_id,)
                )
                product = cur.fetchone()
                if not product or product["stock"] < item.quantity:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Insufficient stock for product {item.product_id}"
                    )

                # Insert order item
                cur.execute(
                    "INSERT INTO order_items (order_id, product_id, quantity) "
                    "VALUES (%s, %s, %s);",
                    (order_id, item.product_id, item.quantity)
                )

                # Decrease stock
                cur.execute(
                    "UPDATE products SET stock = stock - %s WHERE product_id = %s;",
                    (item.quantity, item.product_id)
                )

                # Collect item details
                order_details.append({
                    "product_id": item.product_id,
                    "quantity": item.quantity,
                    "price": product["price"],
                    "subtotal": product["price"] * item.quantity
                })

            # Commit transaction
            cur.execute("COMMIT;")
            return {
                "order_id": order_id,
                "customer_id": order.customer_id,
                "items": order_details,
                "message": "Order created successfully"
            }

        except Exception as e:
            cur.execute("ROLLBACK;")
            raise HTTPException(status_code=400, detail=str(e))

# ────────────────────────────────────────────────
# STATISTICS ENDPOINTS
# ────────────────────────────────────────────────

@app.get("/statistics/users")
def get_user_statistics():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT 
                c.customer_id,
                c.first_name || ' ' || c.last_name AS full_name,
                COUNT(o.order_id) AS order_count,
                COALESCE(SUM(oi.quantity * p.price), 0) AS total_spent
            FROM customers c
            LEFT JOIN orders o ON c.customer_id = o.customer_id
            LEFT JOIN order_items oi ON o.order_id = oi.order_id
            LEFT JOIN products p ON oi.product_id = p.product_id
            GROUP BY c.customer_id
            ORDER BY total_spent DESC;
        """)
        return cur.fetchall()


@app.get("/statistics/products")
def get_product_statistics():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT 
                p.product_id,
                p.name,
                COUNT(oi.order_item_id) AS order_count,
                COALESCE(SUM(oi.quantity * p.price), 0) AS turnover
            FROM products p
            LEFT JOIN order_items oi ON p.product_id = oi.product_id
            GROUP BY p.product_id
            ORDER BY turnover DESC;
        """)
        return cur.fetchall()