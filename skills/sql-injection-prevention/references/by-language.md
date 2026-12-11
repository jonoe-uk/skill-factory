# SQL injection prevention by language and library

## Contents
- How injection happens
- Python (DB-API, psycopg, SQLAlchemy, Django, pandas)
- JavaScript / TypeScript (pg, mysql2, Prisma, Knex, Sequelize)
- Java (JDBC, JPA/Hibernate, MyBatis)
- C# (.NET, Dapper, EF Core)
- Go (database/sql, sqlx)
- Dynamic identifiers, sorting and filters
- IN lists, LIKE, LIMIT
- Stored procedures and dynamic SQL
- Second-order injection
- Error handling

## How injection happens

Injection happens when input becomes part of the SQL *text*, so the parser treats it as
code. Parameters send the SQL and the values separately; the database parses the SQL
first, and the values can never change its structure. That's why parameterization is the
fix and escaping isn't: escaping tries to make data safe *as code*, and gets it wrong for
some encoding, quote style or dialect.

Everything below is the same rule applied to different libraries.

## Python

```python
# DB-API (psycopg, pymysql, sqlite3, pyodbc): placeholders differ by driver
cur.execute("SELECT id, name FROM users WHERE email = %s", (email,))  # psycopg, pymysql
cur.execute("SELECT id, name FROM users WHERE email = ?", (email,))  # sqlite3, pyodbc
cur.execute("SELECT id FROM users WHERE email = %(email)s", {"email": email})  # named

# Wrong, in every driver:
cur.execute(f"SELECT id FROM users WHERE email = '{email}'")
cur.execute("SELECT id FROM users WHERE email = '%s'" % email)  # % formatting, not a parameter
```

`cur.execute(sql % params)` and `cur.execute(sql, params)` look alike. Only the second is
parameterized.

**psycopg 3 identifiers:**

```python
from psycopg import sql

query = sql.SQL("SELECT {cols} FROM {table} WHERE id = %s").format(
    cols=sql.SQL(", ").join(map(sql.Identifier, ["id", "name"])),
    table=sql.Identifier("users"),
)
cur.execute(query, (user_id,))
```

**SQLAlchemy 2.0:**

```python
from sqlalchemy import select, text

stmt = select(User).where(User.email == email)  # expression API: parameterized
session.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email})  # text() with binds

session.execute(text(f"... WHERE email = '{email}'"))  # wrong
select(User).order_by(text(sort))  # wrong: raw SQL from input
select(User).order_by(SORTABLE[sort])  # right: column object from an allowlist
```

**Django:**

```python
User.objects.filter(email=email)  # safe
User.objects.raw("SELECT * FROM auth_user WHERE email = %s", [email])
User.objects.raw(f"SELECT * FROM auth_user WHERE email = '{email}'")  # wrong
qs.extra(where=["name = %s"], params=[name])  # if you must use extra()
```

**pandas:** `pd.read_sql("SELECT ... WHERE d > %(since)s", conn, params={"since": since})`.

## JavaScript / TypeScript

```ts
// node-postgres
await pool.query("SELECT id FROM users WHERE email = $1", [email]);
await pool.query(`SELECT id FROM users WHERE email = '${email}'`);   // wrong

// mysql2
await conn.execute("SELECT id FROM users WHERE email = ?", [email]);

// Prisma
await prisma.$queryRaw`SELECT id FROM users WHERE email = ${email}`;      // tagged template: parameterized
await prisma.$queryRawUnsafe(`SELECT id FROM users WHERE email = '${email}'`);  // wrong

// Knex
knex("users").where({ email });                                   // safe
knex.raw("SELECT id FROM users WHERE email = ?", [email]);        // safe
knex.raw(`SELECT id FROM users WHERE email = '${email}'`);        // wrong

// Sequelize
User.findAll({ where: { email } });                               // safe
sequelize.query("SELECT * FROM users WHERE email = :email", { replacements: { email } });
Sequelize.literal(`email = '${email}'`);                          // wrong
```

Note the difference between Prisma's `$queryRaw` (tagged template: safe) and
`$queryRaw(...)` called with a pre-built string, or `$queryRawUnsafe` (unsafe).

## Java

```java
try (PreparedStatement ps = conn.prepareStatement("SELECT id FROM users WHERE email = ?")) {
    ps.setString(1, email);
    ResultSet rs = ps.executeQuery();
}

// JPA / Hibernate
em.createQuery("SELECT u FROM User u WHERE u.email = :email", User.class)
  .setParameter("email", email);
em.createQuery("SELECT u FROM User u WHERE u.email = '" + email + "'");   // wrong (JPQL injection)

// Spring Data
@Query("SELECT u FROM User u WHERE u.email = :email")
User findByEmail(@Param("email") String email);
```

**MyBatis:** `#{email}` is a parameter, `${email}` is string substitution. Every `${...}` in
a mapper is a finding unless it's an identifier from an allowlist.

## C#

```csharp
using var cmd = new SqlCommand("SELECT id FROM users WHERE email = @email", conn);
cmd.Parameters.Add("@email", SqlDbType.NVarChar, 256).Value = email;

// Dapper
conn.Query<User>("SELECT * FROM users WHERE email = @email", new { email });

// EF Core
db.Users.FromSql($"SELECT * FROM users WHERE email = {email}");        // FormattableString: parameterized
db.Users.FromSqlRaw("SELECT * FROM users WHERE email = {0}", email);   // parameterized
db.Users.FromSqlRaw($"SELECT * FROM users WHERE email = '{email}'");   // wrong: interpolated string
```

`FromSql`/`ExecuteSql` take an interpolated string and parameterize it; the `Raw`
variants don't when you pass an already-interpolated string. The names look alike, so
review every `Raw` call.

## Go

```go
row := db.QueryRowContext(ctx, "SELECT id FROM users WHERE email = $1", email)   // postgres
row := db.QueryRowContext(ctx, "SELECT id FROM users WHERE email = ?", email)    // mysql
db.QueryContext(ctx, fmt.Sprintf("SELECT id FROM users WHERE email = '%s'", email)) // wrong
```

## Dynamic identifiers, sorting and filters

Identifiers can't be parameters. Map input to a fixed set in code:

```python
SORTABLE = {"name": "customer_name", "created": "created_at", "total": "lifetime_value"}
DIRECTIONS = {"asc": "ASC", "desc": "DESC"}


def list_customers(cur, sort: str, direction: str, limit: int):
    column = SORTABLE.get(sort)
    order = DIRECTIONS.get(direction.lower())
    if column is None or order is None:
        raise ValueError("invalid sort")
    cur.execute(
        f"SELECT customer_id, customer_name FROM customers ORDER BY {column} {order} LIMIT %s",  # sql-safe: allowlisted
        (limit,),
    )
```

The dict's *values* are what goes into SQL; the user's string is only a lookup key, so
nothing they send ever reaches the query text.

For dynamic filter builders, build a list of SQL fragments from fixed strings and a
parallel list of parameters:

```python
clauses, params = [], []
if status:
    clauses.append("status = %s")
    params.append(status)
if since:
    clauses.append("created_at >= %s")
    params.append(since)
where = " AND ".join(clauses) or "TRUE"
cur.execute(f"SELECT id FROM orders WHERE {where}", params)  # sql-safe: fragments are constants
```

## IN lists, LIKE, LIMIT

```python
# IN: one placeholder per value, or an array parameter in Postgres
cur.execute(f"SELECT * FROM t WHERE id IN ({', '.join(['%s'] * len(ids))})", ids)  # sql-safe: placeholders only
cur.execute("SELECT * FROM t WHERE id = ANY(%s)", (ids,))  # psycopg, Postgres


# LIKE: escape the wildcards in the value, keep the value a parameter
def like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


cur.execute("SELECT * FROM t WHERE name LIKE %s ESCAPE '\\'", (f"%{like_escape(term)}%",))

# LIMIT/OFFSET: parameters, and bounded in code
limit = max(1, min(int(limit), 100))
cur.execute("SELECT * FROM t ORDER BY id LIMIT %s OFFSET %s", (limit, offset))
```

An empty `IN ()` is a syntax error in most databases; return early on an empty list.
Unescaped `%` in a `LIKE` isn't injection, but lets a user turn a prefix search into a
full scan.

## Stored procedures and dynamic SQL

Stored procedures are only safe if they don't build SQL from their arguments.

```sql
-- SQL Server: parameters stay parameters
DECLARE @sql NVARCHAR(MAX) = N'SELECT id FROM dbo.users WHERE email = @email';
EXEC sp_executesql @sql, N'@email NVARCHAR(256)', @email = @email;

-- identifiers: allowlist first, then QUOTENAME
IF @sort NOT IN (N'name', N'created_at') THROW 50000, 'invalid sort', 1;
SET @sql = N'SELECT id FROM dbo.users ORDER BY ' + QUOTENAME(@sort);

-- wrong
SET @sql = N'SELECT id FROM dbo.users WHERE email = ''' + @email + N'''';
EXEC (@sql);
```

```sql
-- Postgres (PL/pgSQL)
EXECUTE format('SELECT id FROM %I WHERE email = $1', tbl) USING email;
-- %I quotes identifiers, %L quotes literals; prefer USING for values.
```

## Second-order injection

Data stored safely with parameters can still be dangerous later, if another code path
(often a report, export, migration or admin tool) reads it back and concatenates it into
SQL. Treat every value from the database as untrusted when building queries. The same
rules apply: parameters for values, allowlists for identifiers.

## Error handling

Catch driver errors, log them with the request ID, and return a generic message with a
stable code. Database error text can reveal table names, column names, the SQL itself
and sometimes data. Error-based injection relies on seeing it.

```python
try:
    cur.execute(sql, params)
except psycopg.Error:
    log.exception("query failed", extra={"query_name": "list_orders"})
    raise ServiceError("query_failed") from None
```
