import unittest

import duckdb

from history import normalize, evaluate


class HistoryTests(unittest.TestCase):
    def test_duplicates_and_nonappearances(self):
        header = "element,fixture,GW,round,total_points,minutes,opponent_team,team_h_score,team_a_score,kickoff_time,was_home,value,name\n"
        row = "1,8,2,2,0,0,1,1,0,2020-01-01T10:00:00Z,true,40,Test\n"
        values, audit = normalize("2019-20", (header + row + row).encode())
        self.assertEqual(len(values), 1)
        self.assertEqual(audit["duplicates"], 1)
        with self.assertRaises(ValueError):
            normalize("2019-20", (header + row + row.replace("2,2,0", "2,2,5")).encode())

    def test_walk_forward(self):
        with duckdb.connect() as db:
            db.execute("""create table matches as select '2020-21' season,1 player,i fixture,
                least(i,6) gw, i points,90 as minutes, date '2020-01-01' + i::int kickoff
                from range(1,8) t(i)""")
            first = evaluate(db)
            self.assertEqual(first, evaluate(db))
            self.assertEqual(db.execute("select actual,season_mean,last_five from estimates").fetchone(),
                             (13, 3., 3.))
            db.execute("update matches set points=0 where gw=6")
            evaluate(db)
            self.assertEqual(db.execute("select season_mean,last_five from estimates").fetchone(), (3., 3.))
