from domain.history import previous_pairs
from domain.ratings import estimate
from domain.registration import list_entrants
from domain.rounds import current


def detail(conn, code, number):
    row = current(conn, code, number)
    boards = conn.execute(
        "SELECT p.board,p.home,p.away,p.score_gap,r.winner,r.recorded_at,"
        "f.full_home_prob,f.recent_home_prob "
        "FROM pairings p LEFT JOIN receipts r USING(season_code,round_number,board) "
        "LEFT JOIN ("
        "SELECT season_code,round_number,board,"
        " max(CASE WHEN version='full' THEN home_prob END) AS full_home_prob,"
        " max(CASE WHEN version='recent' THEN home_prob END) AS recent_home_prob"
        " FROM forecasts GROUP BY season_code,round_number,board"
        ") f ON (f.season_code,f.round_number,f.board)=(p.season_code,p.round_number,p.board) "
        "WHERE p.season_code=%s AND p.round_number=%s ORDER BY p.board",
        (code, number),
    ).fetchall()
    return {**row, "boards": boards}


def leaderboard(conn, code):
    entrants = list_entrants(conn, code)
    names = [row["nickname"] for row in entrants if row["active"]]
    results = previous_pairs(conn, code)
    ratings, loss = estimate(names, results)
    ranking = [{"nickname": name, "strength": round(ratings[name], 6),
                "wins": sum(row["winner"] == name for row in results)} for name in names]
    ranking.sort(key=lambda row: (-row["strength"], row["nickname"]))
    return {"season": code, "results_used": len(results), "mean_log_loss": round(loss, 6), "ranking": ranking}
