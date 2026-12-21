export interface Order {
  id: string;
  customerId: string;
  lines: { sku: string; qty: number; price: number }[];
}

const API_URL = process.env.ORDERS_API_URL || "http://localhost:4000";
const API_KEY = process.env.ORDERS_API_KEY || "dev-key-123";

export async function fetchOrders(since: string): Promise<Order[]> {
  const res = await fetch(`${API_URL}/orders?since=${since}`, {
    headers: { Authorization: `Bearer ${API_KEY}` },
  });
  return (await res.json()) as Order[];
}

export async function markSynced(id: string) {
  await fetch(`${API_URL}/orders/${id}/synced`, { method: "POST" });
}
