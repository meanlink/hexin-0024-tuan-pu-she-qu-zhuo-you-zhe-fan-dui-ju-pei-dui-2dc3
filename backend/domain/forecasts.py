from math import exp, log

from core.errors import DomainError
from core.jobs import enqueue_once
from domain.history import previous_pairs, recent_pairs
from domain.ratings import estimate
from domain.registration import list_entrants
from domain.rounds import current
from domain.seasons import require

VERSIONS = ("full", "recent")
FORECASTABLE = ("draft", "locked", "closed")


def request_forecast(conn, code, number):
    require(conn, code, lock=True)
    row = current(conn, code, number, lock=True)
    if row["state"] not in FORECASTABLE:
        raise DomainError(409, "Forecasting requires completed board assignments")
    job = enqueue_once(conn, "forecast-round", {"code": code, "number": number})
    return {"season": code, "round": number, "job": job}


def request_scoring(conn, code, number):
    require(conn, code, lock=True)
    row = current(conn, code, number, lock=True)
    if row["state"] != "closed":
        raise DomainError(409, "Scoring starts once the round is finished")
    job = enqueue_once(conn, "score-round", {"code": code, "number": number})
    return {"season": code, "round": number, "job": job}


def home_prob(ratings, home, away):
    gap = ratings[home] - ratings[away]
    if gap >= 0:
        prob = 1 / (1 + exp(-gap))
    else:
        z = exp(gap)
        prob = z / (1 + z)
    return min(max(prob, 1e-9), 1 - 1e-9)


def run_forecast(conn, code, number):
    row = current(conn, code, number, lock=True)
    if row["state"] not in FORECASTABLE:
        raise DomainError(409, "Forecasting requires completed board assignments")
    boards = conn.execute(
        "SELECT board,home,away FROM pairings WHERE season_code=%s AND round_number=%s ORDER BY board",
        (code, number),
    ).fetchall()
    if not boards:
        raise DomainError(409, "This round has no board assignments")
    names = {entry["nickname"] for entry in list_entrants(conn, code) if entry["active"]}
    names |= {board["home"] for board in boards} | {board["away"] for board in boards}
    fitted = {
        "full": estimate(sorted(names), previous_pairs(conn, code))[0],
        "recent": estimate(sorted(names), recent_pairs(conn, code))[0],
    }
    for board in boards:
        for version in VERSIONS:
            prob = round(home_prob(fitted[version], board["home"], board["away"]), 9)
            conn.execute(
                "INSERT INTO forecasts(season_code,round_number,board,version,home_prob) "
                "VALUES (%s,%s,%s,%s,%s) "
                "ON CONFLICT (season_code,round_number,board,version) "
                "DO UPDATE SET home_prob=EXCLUDED.home_prob, computed_at=now()",
                (code, number, board["board"], version, prob),
            )
    return {"season": code, "round": number, "boards": len(boards), "versions": list(VERSIONS)}


def run_scoring(conn, code, number):
    row = current(conn, code, number, lock=True)
    if row["state"] != "closed":
        raise DomainError(409, "Scoring starts once the round is finished")
    boards = conn.execute(
        "SELECT m.board,m.full_prob,m.recent_prob,p.home,r.winner FROM forecast_marks m "
        "JOIN pairings p ON (p.season_code,p.round_number,p.board)=(m.season_code,m.round_number,m.board) "
        "JOIN receipts r ON (r.season_code,r.round_number,r.board)=(m.season_code,m.round_number,m.board) "
        "WHERE m.season_code=%s AND m.round_number=%s AND m.scored ORDER BY m.board",
        (code, number),
    ).fetchall()
    inserted = 0
    for board in boards:
        home_won = board["winner"] == board["home"]
        full_loss = -log(board["full_prob"] if home_won else 1 - board["full_prob"])
        recent_loss = -log(board["recent_prob"] if home_won else 1 - board["recent_prob"])
        cursor = conn.execute(
            "INSERT INTO forecast_scores(season_code,round_number,board,full_loss,recent_loss) "
            "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (season_code,round_number,board) DO NOTHING",
            (code, number, board["board"], round(full_loss, 6), round(recent_loss, 6)),
        )
        inserted += cursor.rowcount
    return {"season": code, "round": number, "scored_boards": len(boards), "new_scores": inserted}


def season_score(conn, code):
    require(conn, code)
    totals = conn.execute(
        "SELECT count(*) AS boards, avg(full_loss) AS full_loss, avg(recent_loss) AS recent_loss "
        "FROM forecast_scores WHERE season_code=%s",
        (code,),
    ).fetchone()
    missed = conn.execute(
        "SELECT count(*) AS boards FROM forecast_marks WHERE season_code=%s AND NOT scored",
        (code,),
    ).fetchone()["boards"]
    boards = totals["boards"]

    def mean(value):
        return round(value, 6) if value is not None else None

    return {
        "season": code,
        "scored_boards": boards,
        "missed_boards": missed,
        "versions": {
            "full": {"boards": boards, "mean_log_loss": mean(totals["full_loss"])},
            "recent": {"boards": boards, "mean_log_loss": mean(totals["recent_loss"])},
        },
    }
