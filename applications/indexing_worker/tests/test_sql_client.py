import indexing_worker.sql_client as sql_client


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.query = None
        self.params = None

    def execute(self, query, *params):
        self.query = query
        self.params = params

    def fetchall(self):
        return self.rows


def test_load_search_exclusions_filters_by_source_index():
    cursor = FakeCursor([
        ("document", None),
        ("chunk", 7),
        ("chunk", 7),
    ])

    result = sql_client._load_search_exclusions_with_cursor(
        cursor,
        "doc-1",
        "contracts-v1",
    )

    assert "source_index = ?" in cursor.query
    assert cursor.params == ("doc-1", "contracts-v1")
    assert result == {
        "document_excluded": True,
        "excluded_chunk_indices": [7],
    }
