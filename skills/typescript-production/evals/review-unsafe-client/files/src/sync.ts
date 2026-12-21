import { fetchOrders, markSynced } from "./api";
import { saveOrder } from "./db";

export async function syncOrders(since: string) {
  try {
    const orders = await fetchOrders(since);
    let total = 0;
    orders.forEach(async (order: any) => {
      const orderTotal = order.lines.reduce((s, l) => s + l.qty * l.price, 0);
      total += orderTotal;
      await saveOrder(order.id, order.customerId, orderTotal);
      markSynced(order.id);
    });
    console.log(`synced ${orders.length} orders, total £${total}`);
  } catch (e) {}
}
