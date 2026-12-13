from pg2ch.db import clickhouse_statements, read_sql


def test_semicolon_inside_a_comment_does_not_split_a_statement():
    script = "-- first; still a comment\nCREATE TABLE a (x UInt8);\n\n-- note\nCREATE TABLE b (y UInt8);\n"
    assert clickhouse_statements(script) == ["CREATE TABLE a (x UInt8)", "CREATE TABLE b (y UInt8)"]


def test_shipped_clickhouse_schema_has_two_tables():
    statements = clickhouse_statements(read_sql("clickhouse_schema.sql"))
    assert [s.split()[5] for s in statements] == ["orders", "sync_state"]
