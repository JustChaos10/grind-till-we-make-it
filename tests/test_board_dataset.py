"""The board carries the dataset facts, so a page load needs no request for them."""

from sqlalchemy import event

from database import engine


def statements(client, path):
    sent = []

    def executed(_connection, _cursor, statement, *_):
        sent.append(statement)

    event.listen(engine.sync_engine, "after_cursor_execute", executed)
    try:
        response = client.get(path)
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", executed)
    assert response.status_code == 200, response.text
    return response.json(), sent


def test_the_board_sends_what_the_metadata_route_sends(client):
    assert client.post("/api/seed", params={"profile": "compact"}).status_code == 200
    try:
        board, board_statements = statements(client, "/api/flow-board")
        metadata, metadata_statements = statements(client, "/api/factory/metadata")
        assert board["dataset"] == metadata
        assert metadata["dataset_profile"] == "compact" and metadata["dataset_id"]
        assert board["needs_decision"]["total"] == client.get("/api/exceptions").json()["total"]
        # The facts are read once for the board and its inbox summary together.
        assert set(metadata_statements) <= set(board_statements)
        assert all(board_statements.count(statement) == 1 for statement in metadata_statements)
        # Of the newest demo import only the ID is read, not the row with its rejected rows.
        assert not [statement for statement in board_statements if "rejected_rows" in statement]
    finally:
        assert client.post("/api/seed").status_code == 200
