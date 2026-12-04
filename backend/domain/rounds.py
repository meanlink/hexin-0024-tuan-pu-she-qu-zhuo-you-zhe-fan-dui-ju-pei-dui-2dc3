from core.errors import DomainError
from core.jobs import enqueue, enqueue_once
from domain.seasons import require


def current(conn, code, number, *, lock=False):
    query = "SELECT * FROM rounds WHERE season_code=%s AND number=%s" + (" FOR UPDATE" if lock else "")
    round_row = conn.execute(query, (code, number)).fetchone()
    if round_row is None:
        raise DomainError(404, "Round was not found")
    return round_row


def schedule(conn, code):
    season = require(conn, code, lock=True)
    if season["state"] == "closed":
        raise DomainError(409, "Season has already closed")
    if conn.execute("SELECT 1 FROM rounds WHERE season_code=%s AND state<>'closed'", (code,)).fetchone():
        raise DomainError(409, "A round is already awaiting disposition")
    number = conn.execute(
        "SELECT coalesce(max(number),0)+1 AS number FROM rounds WHERE season_code=%s", (code,)
    ).fetchone()["number"]
    if number > 15:
        raise DomainError(409, "Round capacity is exhausted")
    total = conn.execute(
        "SELECT count(*) AS total FROM entrants WHERE season_code=%s AND active", (code,)
    ).fetchone()["total"]
    if total < 4 or total % 2 or total > 2 * season["board_limit"]:
        raise DomainError(409, "Pairing requires an even roster of at least four with enough boards")

    job = enqueue(conn, "pair-round", {"code": code, "number": number})
    round_row = conn.execute(
        "INSERT INTO rounds(season_code,number,state,job_id) VALUES (%s,%s,'pairing',%s) RETURNING *",
        (code, number, job["id"]),
    ).fetchone()
    conn.execute("UPDATE seasons SET state='running' WHERE code=%s", (code,))
    return round_row


def lock_tables(conn, code, number):
    require(conn, code, lock=True)
    row = current(conn, code, number, lock=True)
    if row["state"] != "draft":
        raise DomainError(409, "Only a completed draft can be locked")
    boards = conn.execute(
        "SELECT p.board,"
        " max(CASE WHEN f.version='full' THEN f.home_prob END) AS full_prob,"
        " max(CASE WHEN f.version='recent' THEN f.home_prob END) AS recent_prob"
        " FROM pairings p LEFT JOIN forecasts f"
        " ON (f.season_code,f.round_number,f.board)=(p.season_code,p.round_number,p.board)"
        " WHERE p.season_code=%s AND p.round_number=%s GROUP BY p.board ORDER BY p.board",
        (code, number),
    ).fetchall()
    missed = 0
    for board in boards:
        scored = board["full_prob"] is not None and board["recent_prob"] is not None
        missed += 0 if scored else 1
        conn.execute(
            "INSERT INTO forecast_marks(season_code,round_number,board,scored,full_prob,recent_prob)"
            " VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (season_code,round_number,board) DO NOTHING",
            (code, number, board["board"], scored,
             board["full_prob"] if scored else None,
             board["recent_prob"] if scored else None),
        )
    locked = conn.execute(
        "UPDATE rounds SET state='locked' WHERE season_code=%s AND number=%s RETURNING *", (code, number)
    ).fetchone()
    return {**locked, "boards": len(boards), "forecast_misses": missed}


def discard(conn, code, number):
    require(conn, code, lock=True)
    row = current(conn, code, number, lock=True)
    if row["state"] != "rejected":
        raise DomainError(409, "Only a rejected schedule may be discarded")
    conn.execute("DELETE FROM rounds WHERE season_code=%s AND number=%s", (code, number))
    return {"season_code": code, "discarded_round": number}


def finish(conn, code, number):
    require(conn, code, lock=True)
    row = current(conn, code, number, lock=True)
    if row["state"] != "locked":
        raise DomainError(409, "Lock the board assignments before closing a round")
    outstanding = conn.execute(
        "SELECT 1 FROM pairings p LEFT JOIN receipts r USING(season_code,round_number,board) "
        "WHERE p.season_code=%s AND p.round_number=%s AND r.winner IS NULL", (code, number)
    ).fetchone()
    if outstanding:
        raise DomainError(409, "Every occupied board must submit a result")
    closed = conn.execute(
        "UPDATE rounds SET state='closed' WHERE season_code=%s AND number=%s RETURNING *", (code, number)
    ).fetchone()
    enqueue_once(conn, "score-round", {"code": code, "number": number})
    return closed
