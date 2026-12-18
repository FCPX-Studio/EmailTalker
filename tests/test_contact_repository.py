from sqlalchemy.dialects import postgresql

from repositories.contact_repository import segment_bundle_ids_query


def test_segment_query_keeps_plugins_only() -> None:
    query = segment_bundle_ids_query(42).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    sql = str(query)
    assert '"OrderItem".order_id = 42' in sql
    assert "\"Product\".type IN ('plugin')" in sql
    assert sql.startswith("SELECT DISTINCT")
