# Testing for SQL injection

Tests that prove values are treated as data. Run them through the real API, not against helper functions.

## Injection tests for application code

Store the payload through the normal API, read it back, and assert it's unchanged and
nothing else happened:

```python
PAYLOADS = [
    "' OR '1'='1",
    "'; DROP TABLE users; --",
    "1 UNION SELECT username, password FROM users --",
    "\\'; SELECT pg_sleep(5); --",
    "%' AND 1=1 --",
    "admin'/*",
    "１' OR '1'='1",  # full-width digit; some normalisers turn it into ASCII
]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_search_treats_input_as_data(client, payload):
    r = client.get("/customers", params={"q": payload})
    assert r.status_code == 200
    assert r.json() == []  # no rows match the literal string
    assert client.get("/customers/count").json()["n"] == SEEDED_CUSTOMERS  # nothing dropped


def test_sort_rejects_unknown_columns(client):
    assert client.get("/customers", params={"sort": "name; DROP TABLE x"}).status_code == 422
```

Also measure response time for the `pg_sleep` payload. A response that takes 5 seconds
means it ran.
