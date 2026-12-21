import { Pool } from "pg";

const pool = new Pool({ connectionString: process.env.DATABASE_URL });

export async function saveOrder(id: string, customerId: string, total: number) {
  await pool.query(
    "INSERT INTO orders (id, customer_id, total) VALUES ($1, $2, $3) ON CONFLICT (id) DO UPDATE SET total = $3",
    [id, customerId, total],
  );
}
