"""The mudlog PDF reader's harder cases, its marking, and the Lab's path for
a printout PDF dropped on its own (mudlog_pdf_app.py).

Every printout here is made in the test (see test_mudlog_pdf.py), never a
client's.

Run: python3 -m unittest tests.test_mudlog_pdf_app
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

try:
    import fitz
except ImportError:          # pragma: no cover
    fitz = None

if fitz:
    import mudlog_key as K
    import mudlog_pdf as M
    import mudlog_pdf_app as A
    import test_mudlog_pdf as T

PPM = 72 / 0.0254 / 240


def one_line(values, lo=0.0, hi=500.0, overshoot=True):
    """a curve drawn the way LogViewer draws it with one line: inside the
    scale the line; past its high end the line stops at the first reading
    past it (drawn past the edge, cut off on the page) and goes on one width
    lower, in from the low end, both drawn where it crosses. -> series of
    shares, one per reading"""
    span = hi - lo
    out, prev = [], None
    for v in values:
        p = (v - lo) / span
        here = []
        if p <= 1:
            here.append(p)
            if prev is not None and prev > 1 and overshoot:
                here.append(p - 1)               # the wrap line, coming back
        else:
            here.append(p - 1)                   # the wrap line
            if prev is not None and prev <= 1 and overshoot:
                here.append(p)                   # the line run past the edge
        out.append(here)
        prev = p
    return out


@unittest.skipUnless(fitz, "needs PyMuPDF")
class OneLine(unittest.TestCase):
    def read(self, series, lo=0.0, hi=500.0):
        return [r and r[0] for r in M.read_one_line(series, lo, hi)]

    def test_a_wrap_read_where_the_line_runs_past_the_edge(self):
        vals = [300, 400, 480, 510, 560, 620, 560, 490, 400]
        got = self.read(one_line(vals))
        for v, g in zip(vals, got):
            self.assertAlmostEqual(g, v, delta=0.5)

    def test_a_one_off_pair_in_a_scribble_is_not_a_wrap(self):
        # the line zig-zags across the track; for one depth an edge-crossing
        # stroke sits a track width from the line, then the line jumps on
        series = [[0.1], [0.11], [0.074, 1.069], [0.52], [0.15], [0.06], [0.06], [0.06]]
        got = self.read(series)
        self.assertTrue(all(g < 500 for g in got if g is not None), got)

    def test_a_jump_up_does_not_go_below_the_scale(self):
        # a real sharp rise from near nothing: in the scale, not below it
        series = [[0.05], [0.05], [0.9], [0.9]]
        got = self.read(series)
        self.assertAlmostEqual(got[-1], 450, delta=1)

    def test_a_dip_under_a_scale_that_starts_above_nothing(self):
        # gamma 50 - 150: the line runs just under 50 (drawn wrapped in at
        # the top, with the line itself just past the low edge) and back up
        series = [[0.05], [0.03], [-0.02, 0.98], [-0.03, 0.97], [0.02, 1.02], [0.05, 1.05], [0.3], [0.31]]
        got = [r and r[0] for r in M.read_one_line(series, 50.0, 150.0, under=True)]
        for g, want in zip(got, (55, 53, 48, 47, 52, 55, 80, 81)):
            self.assertAlmostEqual(g, want, delta=0.6)
        # a scale from nothing (gas 0 - 500) is run under by junk readings
        # (a pair one width apart by the low edge, where the line just was)
        got = [r and r[0] for r in M.read_one_line([[0.05], [0.03], [-0.02, 0.98], [0.97], [0.04, 1.04], [0.05]],
                                                   0.0, 500.0)]
        self.assertAlmostEqual(got[2], -10, delta=1)
        self.assertAlmostEqual(got[-1], 25, delta=1)
        # a log scale is not
        got = [r and r[0] for r in M.read_one_line([[0.05], [0.03], [-0.02, 0.98], [0.97]], 0.2, 2000.0)]
        self.assertAlmostEqual(got[2], 0.2 + 0.98 * 1999.8, delta=1)

    def test_the_null_drawn_as_a_reading_is_a_gap(self):
        # gas 0 - 10000: the log's null (-999.25) sits just past the low
        # edge, and the line dips to it (its copy one width on, at the top)
        pn = (M.NULL - 0) / 10000.0
        line = [(100.0, 0.14, 100.4, 0.14), (100.4, 0.14, 100.5, pn), (100.5, pn, 100.6, 0.3),
                (100.4, 1.14, 100.5, pn + 1), (100.5, pn + 1, 100.6, 1.3)]
        self.assertEqual(M._null_dips(line, 100.0, 0.1, 0.0, 10000.0), set(range(2, 9)))   # 0.3 m either side
        self.assertEqual(M._null_dips(line, 100.0, 0.1, 0.0, 150.0), set())     # far off: no dip drawn
        # the copy of the dip, then the line and its copy back up from it
        series = [[0.14]] * 4 + [[0.125, 1.127], [0.915], [0.065, 1.067], [0.3, 1.3], [0.32]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 10000.0, nulls={6})]
        self.assertIsNone(got[6])
        self.assertAlmostEqual(got[8], 3200, delta=1)                        # not wrapped
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 10000.0)]
        self.assertAlmostEqual(got[8], 13200, delta=1)                       # (without: read as a wrap)

    def test_just_under_the_low_edge_of_a_scale_from_nothing(self):
        # gas 0 - 10000 runs down to just under 0 (junk readings): the line
        # goes out of the low edge and comes in at the top with nothing
        # drawn across the track, then back up from the low edge
        series = [[0.047, 1.049], [0.021, 1.023], [-0.004, 0.997]] + [[0.9948]] * 5 + \
                 [[0.0136, 1.0154], [0.0636, 1.0653], [0.1135, 1.1152], [0.2], [0.2]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 10000.0)]
        for g in got[3:8]:
            self.assertLess(abs(g), 200)                                     # about nothing, not 9948
        self.assertAlmostEqual(got[-1], 2000, delta=1)                       # not wrapped
        # a real leap up is drawn across the track
        series = [[0.05], [0.05], [0.5], [0.96], [0.96]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 10000.0)]
        self.assertAlmostEqual(got[-1], 9600, delta=1)

    def test_off_the_top_edge_and_in_at_the_low_one_is_a_wrap(self):
        # nothing drawn across the track between: the line went past the
        # top and goes on in from the low edge, climbing slowly
        series = [[0.9], [0.95], [0.995], [], [0.01], [0.02], [0.03], [0.04]]
        got = self.read(series, 0.0, 150.0)
        self.assertAlmostEqual(got[-1], 156, delta=1)
        # a real drop is drawn across the track
        series = [[0.9], [0.95], [0.995], [0.5], [0.01], [0.02], [0.03], [0.04]]
        got = self.read(series, 0.0, 150.0)
        self.assertAlmostEqual(got[-1], 6, delta=1)

    def test_a_dashed_line_dropping_is_not_a_wrap(self):
        # a dashed line: between readings only its dashes are drawn (moves),
        # down through the middle of the track; the drop is real
        series = [[0.8], [0.8], [], [], [], [0.18], [0.18], [0.3], [0.62], [0.62]]
        moves = [[]] * 2 + [[(0.755, 0.775)], [(0.515, 0.535)], [(0.215, 0.235)]] + [[]] * 5
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, moves)]
        self.assertAlmostEqual(got[5], 180, delta=1)
        # with nothing drawn between, the same jump is a wrap
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, [[]] * 10)]
        self.assertAlmostEqual(got[5], 1180, delta=1)

    def test_junk_under_a_scale_from_nothing_sits_flat(self):
        # gas 0 - 1000 along the bottom, then a pair by the low edge: junk
        # just under; flat for 2 m it stays junk
        lead = [[0.06], [0.05], [0.04], [0.03]]
        flat = lead + [[-0.005, 0.995]] + [[0.995]] * 20 + [[0.02, 1.02], [0.05]]
        got = [r and r[0] for r in M.read_one_line(flat, 0.0, 1000.0)]
        self.assertTrue(all(g is None or abs(g) <= 20 for g in got[4:-1]), got)
        # a line in from the top that moves for over 1 m is the reading: a
        # wrapped line run out of the bottom, not junk
        moving = lead + [[-0.005, 0.995]] + [[0.99 - 0.01 * j] for j in range(20)]
        got = [r and r[0] for r in M.read_one_line(moving, 0.0, 1000.0)]
        self.assertAlmostEqual(got[-1], 800, delta=2)

    def test_a_dashed_wrapped_line_back_in_at_the_top(self):
        # gas 0 - 2500 wrapped (along the bottom), then the dashed line runs
        # out of the low end and comes in again by the top, falling across
        # the track: the reading is back in the scale
        series = [[0.9], [0.95], [0.03], [0.04], [], [], [], [0.26], [0.27]]
        moves = [[]] * 4 + [[(0.019, 0.039)], [(0.937, 0.965), (0.854, 0.882)], [(0.52, 0.548), (0.353, 0.381)],
                            []] + [[]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 2500.0, moves)]
        self.assertAlmostEqual(got[3], 2600, delta=1)                        # wrapped
        self.assertAlmostEqual(got[-1], 675, delta=1)                        # back in the scale

    def test_another_line_out_of_the_top_is_no_wrap(self):
        # the curve carries on at 0.55 in the middle of its track; another
        # line of its colour runs out of the top beside it
        series = [[0.53], [0.54], [0.549, 0.028, 1.028], [0.559, 0.051, 1.051], [0.568], [0.57]]
        got = self.read(series, 90.0, 0.0)
        self.assertAlmostEqual(got[-1], 90 - 0.57 * 90, delta=0.5)

    def test_back_by_the_top_after_a_gap_is_under_the_scale(self):
        # gamma 50 - 120 at 61, nothing drawn for 3 m, then only the copy in
        # from the top (the reading 44 is under the scale): not 114
        series = [[0.16], [0.164], [0.167]] + [[]] * 31 + [[0.919], [0.919], [0.925], [0.936]]
        got = self.read(series, 50.0, 120.0)
        got = [r and r[0] for r in M.read_one_line(series, 50.0, 120.0, under=True)]
        self.assertAlmostEqual(got[-1], 50 + (0.936 - 1) * 70, delta=0.5)
        # on a scale from nothing the copy is not read under
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 150.0)]
        self.assertAlmostEqual(got[-1], 0.936 * 150, delta=0.5)

    def test_a_sharp_junk_dip_under_a_scale_from_nothing(self):
        # gas 0 - 1000 at 260, a junk reading far under (its bottom cut off
        # the page): down to -0.25, back up from -0.37 within 0.5 m
        line = [(100.0, 0.26, 100.3, 0.26), (100.3, 0.18, 100.4, -0.25), (100.6, -0.37, 100.7, 0.0),
                (100.7, 0.0, 100.8, 0.26)]
        got = M._junk_dives(line, 100.0, 0.1, 0.0, 1000.0)
        self.assertTrue({4, 5, 6} <= got and 0 not in got, got)
        # a wrapped line run out of the low end goes on down: no dip
        line = [(100.0, 0.1, 100.3, 0.05), (100.3, 0.05, 100.4, -0.25)]
        self.assertEqual(M._junk_dives(line, 100.0, 0.1, 0.0, 1000.0), set())
        # read as junk only where the reading was in the scale
        series = [[0.26]] * 4 + [[0.7], [0.35], [0.6], [0.036, 1.033], [0.26], [0.26]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, dives={4, 5, 6, 7})]
        self.assertAlmostEqual(got[-1], 260, delta=1)
        series = [[0.9], [0.95], [0.99], [0.03, 1.03], [0.04, 1.04], [0.94, -0.06], [0.8, -0.2], [0.9, -0.1],
                  [0.06, 1.06], [0.1]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 500.0, dives={4, 5, 6, 7, 8})]
        self.assertAlmostEqual(got[-1], 550, delta=1)                       # wrapped before: still read

    def test_a_curve_read_from_under_its_scale(self):
        # gamma 50 - 150 starting at 35 (under): only the copy in from the
        # top is drawn, then up past 50, the main line in from the low end
        series = [[0.85], [0.86], [0.9], [0.95], [0.99, -0.01], [0.04, 1.04], [0.1], [0.3], [0.32]]
        got = [r and r[0] for r in M.read_one_line(series, 50.0, 150.0, under=True, k0=-1)]
        self.assertAlmostEqual(got[0], 35, delta=0.5)
        self.assertAlmostEqual(got[-1], 82, delta=0.5)

    def test_a_mudlogs_own_no_reading_drawn_flat(self):
        # gas 0 - 2000: -99.99 for a stretch is drawn (dashed) just under the
        # low edge, its copy flat at 0.95 inside the track
        pc = 1 + M.JUNK / 2000.0
        line = [(100.0, 0.3, 100.1, -0.05)] + [(100.1 + 0.3 * j, pc, 100.3 + 0.3 * j, pc) for j in range(8)]
        got = M._junk_flats(line, 100.0, 0.1, 0.0, 2000.0)
        self.assertTrue(set(range(2, 22)) <= got, sorted(got))
        self.assertEqual(M._junk_flats(line, 100.0, 0.1, 50.0, 150.0), set())        # not a scale from nothing
        # read as the log holds it, under the scale; the line in again after
        series = [[0.3], [0.2]] + [[pc]] * 20 + [[0.02, 1.02], [0.1], [0.12]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 2000.0, junk=set(range(2, 22)))]
        self.assertEqual(got[5], M.JUNK)
        self.assertAlmostEqual(got[-1], 240, delta=1)

    def test_the_no_reading_flat_moving_at_its_end_is_still_junk(self):
        # gas 0 - 300: -99.99 drawn flat (its copy at 0.667), the copy
        # moving at its very end, then the line back up from under the
        # scale: back in it, not a width over
        pc = 1 + M.JUNK / 300.0
        series = [[0.68]] * 3 + [[pc]] * 40 + [[pc + 0.06], [0.898, -0.097], [0.065, 1.062], [0.227, 1.226],
                                               [0.386], [0.45]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 300.0, junk=set(range(3, 44)))]
        self.assertEqual(got[10], M.JUNK)
        self.assertAlmostEqual(got[-1], 135, delta=1)

    def test_nothing_drawn_on_both_edges_after_a_low_reading(self):
        # gas 0 - 500 down to nothing (-3): drawn just under the low edge and
        # along the top; then up from nothing: no wrap
        series = [[0.05], [0.02], [-0.006, 0.996], [-0.008, 0.994], [0.006, 1.008], [0.013, 1.015], [0.03], [0.05]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 500.0)]
        self.assertEqual(got[2:4], [0.0, 0.0])
        self.assertAlmostEqual(got[-1], 25, delta=1)
        # from by the top, the same pair is the top (gamma 0 - 150 at 150)
        series = [[0.95], [0.98], [0.008, 0.996], [0.02], [0.05]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 150.0)]
        self.assertGreater(got[2], 140)

    def test_after_a_long_gap_the_line_starts_afresh(self):
        # the line high in the track, then nothing for 4 m, then low: no
        # wrap is read across the gap
        series = [[0.8]] * 5 + [[]] * 40 + [[0.15], [0.3], [0.6], [0.62]]
        got = self.read(series)
        self.assertAlmostEqual(got[45], 75, delta=1)
        self.assertAlmostEqual(got[-1], 310, delta=1)

    def test_a_line_back_a_width_off_after_a_short_gap_read_again(self):
        # gamma 50 - 150: in the scale, a null (4 readings of nothing), then
        # read a width high (k 1) for the rest; read again from the
        # stretch from k -1 it is in the scale: kept from there on
        ok = [(80.0, True)] * 30
        high = [(180.0, True)] * 60
        got = ok + [None] * 4 + high
        seen = []

        def read_from(s_, k0):
            seen.append((s_, k0))
            return [(80.0, True)] * 60 if k0 == -1 else [(280.0, True)] * 60

        def past(g):
            rs = [r[0] for r in g if r]
            return sum(not 48 <= v <= 152 for v in rs) / len(rs) if rs else 0.0
        M._reread_after_short_gaps(got, read_from, past, (-1, 1))
        self.assertEqual(got[:34], ok + [None] * 4)
        self.assertEqual(got[34:], [(80.0, True)] * 60)
        self.assertEqual(seen[0], (34, -1))
        # a stretch really past its scale that no level brings in stays
        got = ok + [None] * 4 + high
        M._reread_after_short_gaps(got, lambda s_, k0: [(380.0, True)] * (len(got) - s_), past, (-1, 1))
        self.assertEqual(got[34:], high)
        # nor is a short one read again
        got = ok + [None] * 4 + high[:10]
        M._reread_after_short_gaps(got, read_from, past, (-1, 1))
        self.assertEqual(got[34:], high[:10])
        # nor anything in a line read in its scale most of the way (one
        # really past it for a while)
        got = ok * 3 + [None] * 4 + high
        M._reread_after_short_gaps(got, read_from, past, (-1, 1))
        self.assertEqual(got[94:], high)

    def test_a_line_a_width_off_from_an_edge_to_the_end_read_again(self):
        # gas 0 - 1000: in the scale, then read a width high (1100 for 100)
        # from a crossing to the end, most of the curve: read again afresh
        # from where it went past, kept from there on
        past = lambda g: (lambda rs: sum(not -20 <= v <= 1020 for v in rs) / len(rs) if rs else 0.0)(
            [r[0] for r in g if r and r[1]])
        seen = []

        def read_from(s_, k0):
            seen.append((s_, k0))
            return [(100.0, True)] * (len(got) - s_)
        ok, high = [(500.0, True)] * 20, [(1100.0, True)] * 80
        got = ok + high
        M._reread_past_runs(got, read_from, past, -20, 1020)
        self.assertEqual(got, ok + [(100.0, True)] * 80)
        self.assertEqual(seen, [(20, 0)])
        # a run past the scale for less than half the curve is left so
        # (gas really past its scale for a while)
        got = ok * 5 + high
        M._reread_past_runs(got, read_from, past, -20, 1020)
        self.assertEqual(got[100:], high)
        # unless it starts straight after a dive under the scale (the line
        # back from the null cannot have gone over the top on the way)
        got = ok * 5 + [(-999.0, False), (1001.0, True)] + high
        M._reread_past_runs(got, read_from, past, -20, 1020)
        self.assertEqual(got[102:], [(100.0, True)] * 80)
        # nor is a short run read again
        got = ok + high[:30]
        M._reread_past_runs(got, read_from, past, -20, 1020)
        self.assertEqual(got[20:], high[:30])
        # nor kept where reading afresh is no nearer the scale
        got = ok + high
        M._reread_past_runs(got, lambda s_, k0: [(2005.0, True)] * (len(got) - s_), past, -20, 1020)
        self.assertEqual(got[20:], high)
        # nor, for gas (over its scale most of a lateral for real), where
        # the line went over the top: by the top edge just before, the
        # reading over it follows on (afresh, the line would jump the width
        # of the track)
        got = [(980.0, True)] * 20 + high
        M._reread_past_runs(got, read_from, past, -20, 1020, follow=True)
        self.assertEqual(got[20:], high)
        # a gamma is not over its scale most of the log: the reading before
        # the run may be a width off already, and it is read afresh anyway
        got = [(980.0, True)] * 20 + high
        M._reread_past_runs(got, read_from, past, -20, 1020)
        self.assertEqual(got[20:], [(100.0, True)] * 80)

    def test_the_line_is_the_width_drawn_most_not_a_grid_of_its_colour(self):
        # a grey curve on a grey grid: the grid's straight runs down the
        # track are longer, but say nothing; the curve's line is the one
        grid = [(0.0, p, 60.0, p) for p in (0.1, 0.2, 0.3, 0.4, 0.5)]
        line = [(d * 0.5, 0.3 + 0.1 * (d % 2), d * 0.5 + 0.5, 0.3 + 0.1 * ((d + 1) % 2)) for d in range(100)]
        self.assertGreater(M._inside(grid), M._inside(line))
        self.assertEqual(M._inside_drawn(grid), 0)
        self.assertAlmostEqual(M._inside_drawn(line), 50.0)

    def test_a_wrap_drawn_under_the_scale_stays_under_while_it_moves(self):
        # 50 - 150: down to the low edge, the pair (just under it, its copy
        # at the top), then the copy moving down past the middle: still
        # under the scale (a reversed sonic 500 - 100 runs far past 500)
        series = [[0.2], [0.1], [0.03], [-0.012, 0.988], [0.9], [0.75], [0.6], [0.45], [0.4]]
        got = [r and r[0] for r in M.read_one_line(series, 50.0, 150.0, under=True, drawn_wraps=True)]
        self.assertAlmostEqual(got[4], 40, delta=0.5)
        self.assertAlmostEqual(got[-1], -10, delta=0.5)
        # not trusted (read_curves trusts it only where that brings the
        # line into its scale): half a width under is back in the scale
        got = [r and r[0] for r in M.read_one_line(series, 50.0, 150.0, under=True)]
        self.assertAlmostEqual(got[-1], 90, delta=0.5)
        # guessed under (back by the top after a gap): half a width under
        # is no reading, the line is back in the scale
        series = [[0.2], [0.15], [], [], [0.92], [0.75], [0.6], [0.45], [0.4]]
        got = [r and r[0] for r in M.read_one_line(series, 50.0, 150.0, under=True)]
        self.assertAlmostEqual(got[4], 42, delta=0.5)
        self.assertAlmostEqual(got[-1], 90, delta=0.5)

    def test_a_line_drawn_down_past_the_low_edge_goes_under(self):
        # gas 0 - 1000 dropping steeply (junk): drawn in one stroke from
        # 113 past the low edge, its copy in at the top: under the scale,
        # not a leap up to 987; back in the scale out of the top after
        series = [[0.365], [0.264], [0.113], [0.987, -0.016], [0.858, -0.145], [0.729, -0.274],
                  [0.916], [0.03, 1.033], [0.146], [0.26]]
        moves = [[(0.365, 0.37)], [(0.264, 0.365)], [(0.113, 0.264)], [(-0.016, 0.113), (0.987, 1.116)],
                 [(-0.145, -0.016), (0.858, 0.987)], [(-0.274, -0.145), (0.729, 0.858)],
                 [(0.729, 0.916)], [(-0.073, 0.03), (0.916, 1.033)], [(0.03, 0.146)], [(0.146, 0.26)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, moves)]
        self.assertAlmostEqual(got[3], -16, delta=1)
        self.assertAlmostEqual(got[-1], 260, delta=1)
        # no stroke down to it (the copy only): the reading by the top
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0)]
        self.assertAlmostEqual(got[3], 987, delta=1)

    def test_a_wrapped_line_drawn_rising_fast_stays_wrapped(self):
        # gamma 0 - 150 rising past the top to 255: wrapped (the pair), then
        # up the track faster than a third of a width a step, drawn up from
        # where it was: still wrapped. With nothing drawn across between
        # the two, a jump up that far is the wrapped line back in the scale
        series = [[0.5], [0.7], [0.9], [0.05, 1.05], [0.45], [0.7], [0.7], [0.7]]
        moves = [[(0.5, 0.5)], [(0.5, 0.7)], [(0.7, 0.9)], [(0.9, 1.05), (-0.1, 0.05)], [(0.05, 0.45)],
                 [(0.45, 0.7)], [(0.7, 0.7)], [(0.7, 0.7)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 150.0, moves)]
        self.assertAlmostEqual(got[4], 217.5, delta=0.5)
        self.assertAlmostEqual(got[-1], 255, delta=0.5)
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 150.0, [[]] * len(series))]
        self.assertAlmostEqual(got[4], 67.5, delta=0.5)

    def test_a_dive_to_the_null_drawn_down_fast(self):
        # gas 0 - 1000 diving to the null (-999.25, one width under): drawn
        # down past the low edge faster than a quarter width a step, its
        # copy in from the top down to the low edge and back up, over the
        # top as the line comes back in from under: back in the scale
        series = [[0.14], [0.14], [0.989, -0.007], [0.712, -0.283], [0.486], [0.28], [0.074], [0.285], [0.494],
                  [0.704], [0.913], [0.093, 1.089], [0.122], [0.108]]
        moves = [[(0.14, 0.14)], [(0.14, 0.14)], [(-0.007, 0.14), (0.989, 1.136)], [(-0.283, -0.007), (0.712, 0.989)],
                 [(-0.365, -0.283), (0.486, 0.63)], [(0.28, 0.486)], [(0.074, 0.28)], [(0.002, 0.074), (0.002, 0.285)],
                 [(0.285, 0.494)], [(0.494, 0.704)], [(0.704, 0.913)], [(-0.082, 0.093), (0.913, 1.089)],
                 [(0.093, 0.122)], [(0.108, 0.122)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, moves, drawn_wraps=True)]
        self.assertAlmostEqual(got[3], -283, delta=1)
        self.assertAlmostEqual(got[-1], 108, delta=1)
        # the same drawn: a line run out of the low edge (no pair), its copy
        # in at the top
        series = [[0.3], [0.195, 1.191], [0.907], [0.593], [0.279], [0.078], [0.086], [0.4], [0.698],
                  [0.96, -0.036], [0.023, 1.018], [0.071], [0.068]]
        moves = [[(0.3, 0.31)], [(0.195, 0.309), (1.191, 1.304)], [(-0.028, 0.195), (0.967, 1.191), (0.907, 0.967)],
                 [(0.593, 0.907)], [(0.279, 0.593)], [(0.078, 0.279)], [(0.002, 0.078), (0.002, 0.086)],
                 [(0.086, 0.4)], [(0.4, 0.698)], [(-0.095, -0.036), (0.698, 0.96)], [(-0.036, 0.023), (0.96, 1.018)],
                 [(0.023, 0.071)], [(0.068, 0.071)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, moves, drawn_wraps=True)]
        self.assertLess(got[2], 0)
        self.assertAlmostEqual(got[-1], 68, delta=1)

    def test_two_lines_the_main_on_both_ends_carries_on(self):
        # gas 0 - 1000 near nothing, drawn as two lines: the main along the
        # low end (a point of it on the high end too), the thin line one
        # width higher: nothing, not past the top twice
        main = [[0.008], [0.005], [0.004, 1.005], [0.004, 1.004], [], []]
        wrap = [[1.009], [1.007], [1.005], [1.005], [1.003], [1.0]]
        got = [r and r[0] for r in M.read_line(main, wrap, 0.0, 1000.0)]
        self.assertTrue(all(v is not None and v < 20 for v in got), got)

    def test_a_fast_fall_to_the_null_its_copy_well_in(self):
        # gas 0 - 1500 falling to the null (-999.25) so fast that by the
        # next reading its copy is already well down from the top: drawn
        # out of the low edge, in at the top: under the scale, back in
        # after it comes over the top again
        series = [[0.054]] * 3 + [[0.881], [0.633], [0.384], [0.7, -0.302], [0.04, 1.042], [0.043], [0.033]]
        moves = [[(0.054, 0.054)]] * 3 + [[(-0.064, 0.054), (0.881, 0.937), (0.937, 1.056)], [(0.633, 0.881)],
                                          [(0.384, 0.633)], [(-0.572, -0.302), (0.332, 0.384), (0.429, 0.7)],
                                          [(-0.302, 0.04), (0.7, 1.042)], [(0.04, 0.054), (1.042, 1.056)],
                                          [(0.033, 0.043)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1500.0, moves, drawn_wraps=True)]
        self.assertLess(got[3], 0)
        self.assertAlmostEqual(got[-1], 49.5, delta=1)
        # not trusted: read along the copy, then over the top
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1500.0, moves)]
        self.assertGreater(got[-1], 1500)

    def test_nothing_drawn_along_an_end_is_that_end(self):
        # gas 0 - 10000 up to its top and along it, the line on the track's
        # edge not drawn apart, then back down from the top: the top all along
        series = [[0.871], [0.945], [0.982]] + [[]] * 10 + [[0.999], [0.896], [0.781]]
        moves = [[(0.834, 0.871)], [(0.871, 0.945)], [(0.945, 0.982)], [(0.982, 0.999)]] + [[]] * 9 + \
                [[(0.999, 0.999)], [(0.896, 0.999)], [(0.781, 0.896)]]
        got = M.read_one_line(series, 0.0, 10000.0, moves)
        self.assertEqual(got[5], (10000.0, False))
        self.assertAlmostEqual(got[-1][0], 7810, delta=1)
        # back somewhere else: no reading in between
        series = [[0.871], [0.945], [0.982]] + [[]] * 10 + [[0.5], [0.45]]
        got = M.read_one_line(series, 0.0, 10000.0, moves[:13] + [[(0.5, 0.5)], [(0.45, 0.5)]])
        self.assertIsNone(got[5])

    def test_up_to_the_top_and_only_its_copy_at_the_low_edge_is_over_it(self):
        # gas 0 - 1000 rising to the top; the next reading only its wrap's
        # copy on the low edge (nothing drawn across): over the top
        series = [[0.932], [0.951, -0.051], [0.982, -0.02], [0.997, -0.005], [-0.0], [0.009], [0.019]]
        moves = [[(0.919, 0.932)], [(0.945, 0.951), (-0.057, -0.051)], [(0.966, 0.982), (-0.035, -0.02)],
                 [(0.982, 0.997), (-0.02, -0.005)], [(0.997, 1.001), (-0.005, -0.001)], [], []]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, moves)]
        self.assertAlmostEqual(got[-1], 1019, delta=1)
        # the crossing itself not drawn (stopped just under the top, a gap)
        series = [[0.928], [0.953], [0.972], [], [], [-0.002], [0.014], [0.027]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, [[]] * 8)]
        self.assertAlmostEqual(got[-1], 1027, delta=1)
        # one reading by the top just after junk is no run up to it: the
        # line coming up from under the scale into it
        series = [[]] * 5 + [[0.943, -0.056], [0.005], [0.005]]
        moves = [[]] * 5 + [[(-0.143, -0.056), (0.853, 0.943)], [(-0.056, 0.005), (0.943, 1.005)], [(0.005, 0.005)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, moves)]
        self.assertLess(got[-1], 100)

    def test_a_fast_fall_under_a_scale_above_nothing(self):
        # gamma 50 - 100 falling fast under 50: drawn out of the low edge,
        # its copy well in from the top by the next reading, back over the
        # top after: under the scale, then back in it
        series = [[0.307], [0.192], [0.048], [0.776], [0.588], [0.862], [0.107, 1.108], [0.253], [0.333]]
        moves = [[(0.307, 0.361)], [(0.192, 0.29)], [(0.048, 0.192)],
                 [(0.026, 0.048), (0.776, 0.944), (-0.058, 0.026), (0.944, 1.028)], [(0.582, 0.776)],
                 [(0.588, 0.862)], [(-0.085, 0.107), (0.862, 0.916), (0.916, 1.108)],
                 [(0.107, 0.253), (1.108, 1.209)], [(0.253, 0.333)]]
        got = [r and r[0] for r in M.read_one_line(series, 50.0, 100.0, moves, under=True, drawn_wraps=True)]
        self.assertLess(got[3], 50)
        self.assertAlmostEqual(got[-1], 66.7, delta=0.5)

    def test_on_both_edges_from_by_the_top_is_the_top(self):
        # gas 0 - 10000 pegged at its top: drawn on the top edge and, its
        # copy, on the low one
        series = [[0.9], [0.95], [0.987]] + [[1.0, -0.002]] * 5 + [[0.97, -0.031], [0.74]]
        got = M.read_one_line(series, 0.0, 10000.0)
        self.assertEqual(got[4], (10000.0, False))
        self.assertAlmostEqual(got[-1][0], 7400, delta=1)

    def test_a_line_running_through_the_nulls_place_is_no_null(self):
        # gas 0 - 10000: the null (-999.25) is drawn at -0.0999 (its copy
        # at 0.9001); a steep rise through 0.9001, its copy starting at
        # -0.0999, is a reading
        pn = M.NULL / 10000.0
        line = [(100.0, 0.7, 100.1, 0.8), (100.1, 0.8, 100.2, pn + 1), (100.2, pn + 1, 100.3, 1.0),
                (100.2, pn, 100.3, -0.0017)]
        self.assertEqual(M._null_dips(line, 100.0, 0.1, 0.0, 10000.0), set())
        # down to it and back up is the null
        line = [(100.0, 0.3, 100.1, pn), (100.1, pn, 100.2, 0.3)]
        self.assertIn(1, M._null_dips(line, 100.0, 0.1, 0.0, 10000.0))

    def test_a_pair_by_the_low_edge_is_in_the_scale(self):
        series = [[0.98], [0.96, -0.04], [0.9]]
        got = self.read(series)
        self.assertAlmostEqual(got[1], 480, delta=1)
        self.assertAlmostEqual(got[2], 450, delta=1)

    def test_a_stroke_across_the_track_back_from_far_past_the_scale_is_no_reading(self):
        # gas 0 - 2000 at nothing (on both edges at once), then 4 m of junk
        # far under the scale (-9100), drawn off the track; coming back the
        # line sweeps across the track in one stroke, then runs along the
        # low edge (its copy along the top) and on up: back near nothing
        series = ([[0.001, 1.001]] * 3 + [[]] * 40 + [[-0.48, 0.515]]
                  + [[0.001, 1.001], [0.001, 1.001], [0.004, 1.004], [0.007, 1.007], [0.014], [0.014]])
        moves = ([[]] * 43 + [[(-0.646, -0.48), (-0.312, 0.348), (0.348, 0.515)]]
                 + [[(-0.48, 0.001), (0.515, 1.001)], [(0.001, 0.001)], [(0.001, 0.004)], [(0.004, 0.007)],
                    [(0.007, 0.014)], [(0.014, 0.014)]])
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 2000.0, moves)]
        self.assertIsNone(got[43])
        self.assertAlmostEqual(got[-1], 28, delta=1)                         # not 2028

    def test_a_dashed_wrapped_line_round_the_low_end_between_readings(self):
        # gas 0 - 500 wrapped, coming down; between two readings the dashed
        # line runs on down to the low edge, in at the top (the dash there
        # starts just past it) and down across the middle: back in the scale
        series = one_line([400, 450, 490, 530, 580, 620, 580, 560]) + [[], [], [], [0.183], [0.19]]
        moves = [[]] * 8 + [[(0.009, 0.027), (0.993, 1.01), (0.888, 0.906)], [(0.45, 0.47)], [(0.3, 0.32)],
                            [(0.183, 0.2)], [(0.183, 0.19)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 500.0, moves)]
        self.assertAlmostEqual(got[7], 560, delta=1)
        self.assertAlmostEqual(got[-1], 95, delta=1)                         # not 595

    def test_a_scale_from_nothing_drawn_right_to_left_wraps_deep(self):
        # gas 2500 - 0: over 2500 the line runs out of the left edge and in
        # from the right; at 3800 the wrapped line is past the middle and
        # still over the scale
        vals = [2000, 2300, 2450, 2600, 3000, 3500, 3800, 3500, 3000]
        pos = [1 - v / 2500.0 for v in vals]
        series = [[p] if p >= 0 else [p + 1] for p in pos]
        series[3] = [pos[3], pos[3] + 1]                                     # the line past the edge and its wrap
        got = [r and r[0] for r in M.read_one_line(series, 2500.0, 0.0, under=True)]
        for g, v in zip(got, vals):
            self.assertAlmostEqual(g, v, delta=2)

    def test_the_null_drawn_flat_a_stroke_to_each_null(self):
        # gas 0 - 10200: a run of nulls (-999.25) drawn as its copy at the
        # top, a stroke from each null to the next and a little off its place
        pn = M.NULL / 10200.0
        q = pn + 1 + 0.002
        line = ([(100.0, 0.3, 100.2, 0.01), (100.2, 0.01, 100.3, pn)]
                + [(100.3 + 0.2 * j, q, 100.5 + 0.2 * j, q) for j in range(6)] + [(101.5, q, 101.6, 0.17)])
        got = M._null_dips(line, 100.0, 0.1, 0.0, 10200.0)
        self.assertTrue(set(range(4, 15)) <= got, sorted(got))
        # a steady reading drawn flat in strokes of 0.2 m elsewhere is no null
        line = [(100.3 + 0.2 * j, 0.5, 100.5 + 0.2 * j, 0.5) for j in range(6)]
        self.assertEqual(M._null_dips(line, 100.0, 0.1, 0.0, 10200.0), set())

    def test_a_line_drawn_out_of_the_low_edge_in_two_strokes_goes_under(self):
        # gas 0 - 1000 falling fast to a little under nothing: the stroke
        # out of the low edge drawn in two pieces, its copy in at the top
        series = [[0.666], [0.644], [0.622], [0.057], [0.966, -0.035], [0.966], [0.966]]
        moves = [[], [(0.644, 0.666)], [(0.622, 0.644)], [(0.057, 0.622)],
                 [(0.044, 0.057), (-0.035, 0.044), (0.966, 1.044)], [(0.966, 0.966)], [(0.966, 0.966)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, moves)]
        for g in got[4:]:
            self.assertAlmostEqual(g, -34, delta=1)                          # not 966

    def test_back_from_just_under_nothing_along_the_low_edge(self):
        # gas 0 - 1000 a little under nothing (its copy along the top, the
        # wrap drawn), then back up from the low edge
        series = [[0.457], [0.147, 1.145], [0.988, -0.013], [0.988], [0.99], [0.992, -0.008],
                  [0.0046, 1.0052], [0.018, 1.018], [0.042], [0.065]]
        moves = [[], [(0.147, 0.457), (1.145, 1.457)], [(0.0, 0.147), (-0.013, 0.0), (0.996, 1.145), (0.988, 0.996)],
                 [(0.988, 0.988)], [(0.988, 0.99)], [(0.99, 0.992)], [(-0.008, 0.0046), (0.992, 1.0052)],
                 [(0.0046, 0.018), (1.0052, 1.018)], [(0.018, 0.042)], [(0.042, 0.065)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, moves, drawn_wraps=True)]
        self.assertAlmostEqual(got[3], -12, delta=1)
        for g, v in zip(got[6:], (0, 18, 42, 65)):
            self.assertAlmostEqual(g, v, delta=6)                            # not -995

    def test_back_down_from_a_spike_far_over_the_scale_is_in_it(self):
        # gamma 0 - 150 at 14, a spike to 1900 (out of the top twice, its
        # copies drawn across), nothing drawn while far over, then the line
        # comes down from over the top and across the track to 14 again
        series = [[0.082]] * 3 + [[0.094], [0.266], [0.77], [], [], [], [1.221], [0.095], [0.092], [0.088]]
        moves = [[]] + [[(0.082, 0.082)]] * 2 + [
            [(0.082, 0.094)], [(0.094, 0.381), (0.381, 1.069), (-0.621, 0.075), (0.075, 0.266)], [(0.266, 0.77)],
            [(0.77, 1.459)], [], [], [(1.221, 1.494)], [(0.805, 1.221), (0.415, 0.805), (0.095, 0.415)],
            [(0.092, 0.095)], [(0.088, 0.092)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 150.0, moves)]
        for g, v in zip(got[-3:], (14.2, 13.8, 13.2)):
            self.assertAlmostEqual(g, v, delta=1)                            # not 164

    def test_back_from_junk_far_under_the_scale_in_one_sweep_is_in_it(self):
        # gas 0 - 1000 at 580, then junk far under it (-9500); coming back
        # the line sweeps up through the track past the top in one row, its
        # copy one width lower ending on the reading (55)
        series = [[0.58]] * 3 + [[]] * 20 + [[-0.071], [0.049, 1.032], [0.115], [0.179]]
        moves = [[]] + [[(0.58, 0.58)]] * 2 + [[(0.08, 0.58), (-0.415, 0.08), (0.58, 1.08)]] + [[]] * 19 + [
            [(-0.205, -0.071)], [(-0.015, 0.049), (-0.071, 0.29), (0.29, 0.79), (0.79, 1.032)],
            [(0.049, 0.115), (1.032, 1.055)], [(0.115, 0.179)]]
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 1000.0, moves)]
        for g, v in zip(got[-3:], (49, 115, 179)):
            self.assertAlmostEqual(g, v, delta=2)                            # not 1049

    def test_a_run_over_the_scale_after_a_gap_from_just_over_the_top_is_read_afresh(self):
        # ROP 0 - 10 just over its top (10.4), a gap of nulls, then read on
        # one width up (12.8) for 6 m: read afresh from after the gap (2.8);
        # not gas (over its scale for real for long), not from well over
        lo, hi = -0.2, 10.2

        def past(rs):
            vs = [r[0] for r in rs if r is not None and r[1]]
            return sum(1 for v in vs if v < lo or v > hi) / len(vs) if vs else 0.0

        def run(before, follow=False, after=12.8):
            got = [(5.0, True)] * 100 + [(before, True)] * 3 + [None] * 5 + [(after, True)] * 60
            M._reread_past_runs(got, lambda s, k0: [(2.8, True)] * (len(got) - s), past, lo, hi, follow=follow)
            return got
        self.assertEqual(run(10.4)[108], (2.8, True))
        self.assertEqual(run(10.4)[102], (10.4, True))
        self.assertEqual(run(10.4, follow=True)[108], (12.8, True))
        self.assertEqual(run(14.0)[108], (12.8, True))
        self.assertEqual(run(10.4, after=10.6)[108], (10.6, True))     # on where it left off: wrapped

    def test_a_wrapped_line_back_down_from_a_spike_over_the_top_stays_wrapped(self):
        # ROP 0 - 2 wrapped at 2.5, a spike up out of the top (to 7.5), and
        # back down across the track to 2.05: still a width over
        series = [[0.274]] * 3 + [[]] * 5 + [[0.026]] * 3
        moves = ([[]] + [[(0.274, 0.274)]] * 2 + [[(0.274, 0.327), (0.327, 0.766), (0.766, 1.197)]] + [[]] * 4
                 + [[(0.026, 0.427), (0.427, 0.862), (0.862, 1.297)]] + [[(0.026, 0.026)]] * 2)
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 2.0, moves, k0=1)]
        for g in got[-3:]:
            self.assertAlmostEqual(g, 2.05, delta=0.02)                      # not 0.05

    def test_a_wrapped_line_by_a_flat_stroke_across_the_track_stays_wrapped(self):
        # ROP 0 - 2 wrapped at 2.3; a flat stroke of its colour across the
        # whole track at one depth is no way out of the low end
        series = [[0.153]] * 3 + [[0.174]] * 3
        moves = ([[]] + [[(0.153, 0.153)]] * 2 + [[(0.153, 0.174), (0.0, 1.001), (1.001, 1.044), (1.162, 1.336)]]
                 + [[(0.174, 0.174)]] * 2)
        got = [r and r[0] for r in M.read_one_line(series, 0.0, 2.0, moves, k0=1)]
        for g in got[-3:]:
            self.assertAlmostEqual(g, 2.35, delta=0.02)                      # not 0.35

    def test_a_steady_reading_where_no_reading_s_copy_lies_is_no_junk(self):
        # gamma 0 - 200: "no reading" (-99.99) drawn flat lies one width on
        # at 100.01, mid-track; a steady 100 come to and left gradually (in
        # a slope or in flat steps) is a reading, jumped to and from is junk
        q = (M.JUNK + 200.0) / 200.0
        flats = [(100.3 + 0.2 * j, q, 100.5 + 0.2 * j, q) for j in range(6)]
        sloped = [(100.0, 0.3, 100.2, 0.45), (100.2, 0.45, 100.3, q)] + flats + [(101.5, q, 101.6, 0.47)]
        stepped = [(100.0, 0.47, 100.3, 0.47)] + flats + [(101.5, 0.52, 101.8, 0.52)]
        jumped = [(100.0, 0.3, 100.2, 0.1), (100.2, 0.1, 100.3, q)] + flats + [(101.5, q, 101.6, 0.1)]
        self.assertEqual(M._junk_flats(sloped, 100.0, 0.1, 0.0, 200.0), set())
        self.assertEqual(M._junk_flats(stepped, 100.0, 0.1, 0.0, 200.0), set())
        self.assertTrue(set(range(4, 15)) <= M._junk_flats(jumped, 100.0, 0.1, 0.0, 200.0))

@unittest.skipUnless(fitz, "needs PyMuPDF")
class Steps(unittest.TestCase):
    def test_a_reading_held_to_its_nearest_recorded_depth(self):
        # read every 0.1 m from 100.0, recorded every 0.5 m: each reading
        # holds from half way to the one before to half way to the next
        vals = [float(i) for i in range(11)]          # 100.0 .. 101.0
        got = M._hold(vals, 100.0, 0.1, 0.5)
        self.assertEqual(got, [0.0, 0.0, 0.0, 5.0, 5.0, 5.0, 5.0, 5.0, 10.0, 10.0, 10.0])

    def test_the_recorded_step_from_corners_in_step(self):
        # a line from reading to reading every 0.5 m (drawn 0.25 m shallow)
        regular = [(100.25 + 0.5 * i, 0.3, 100.75 + 0.5 * i, 0.4) for i in range(60)]
        self.assertEqual(M._recorded_step(regular), 0.5)
        # a line LogViewer drew simplified: corners where it bends, strokes
        # whole numbers of 0.061 m long, some near 0.2 m by chance
        import random
        rnd = random.Random(4)
        d, simplified = 100.0, []
        for _ in range(200):
            L = 0.061 * rnd.choice((2, 3, 3, 4, 5, 6, 7, 8))
            simplified.append((d, 0.3, d + L, 0.4))
            d += L
        self.assertIsNone(M._recorded_step(simplified))

    def test_track_edges_from_the_grid(self):
        lines = [67.0, 170.5, 199.5]
        # a track cut off by the page: no line at its left edge, the grid
        # (every 14.3 pt) puts it a spacing left of the first grid line;
        # the next track's grid close by is no part of it
        grid = [9.5, 24.0, 38.0, 52.5, 77.0, 88.0, 98.0, 108.5]
        a, b = M._grid_edges(grid, lines, 0.0, 67.0)
        self.assertAlmostEqual(a, -4.75, delta=0.3)
        self.assertEqual(b, 67.0)
        # a track with lines at both edges keeps them
        self.assertEqual(M._grid_edges([77.0, 88.0, 98.0, 108.5, 119.0, 129.0, 139.5, 150.0, 160.5],
                                       lines, 67.0, 170.5), (67.0, 170.5))

    def test_held_off_the_end_is_nothing(self):
        got = M._hold([1.0, 2.0, 3.0], 100.2, 0.1, 1.0)
        self.assertEqual(got, [None, None, None])     # 100.2 .. 100.4 hold the reading at 100.0


def header_page(rows):
    """a page of header rows: [(y, [(x, text)])]"""
    doc = fitz.open()
    pg = doc.new_page(width=612, height=792)
    for y, items in rows:
        for x, t in items:
            pg.insert_text((x, y), t, fontsize=9)
    return doc, pg


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Header(unittest.TestCase):
    def test_a_value_goes_on_to_its_next_line(self):
        _doc, pg = header_page([
            (100, [(40, "Surface Coordinates:"), (160, "75.65 m North of South Boundary")]),
            (112, [(160, "650.00 m West of East Boundary")]),
            (124, [(40, "Region:"), (160, "Saskatchewan")])])
        h = M.read_header([pg])
        self.assertEqual(h["surface_coordinates"], "75.65 m North of South Boundary\n650.00 m West of East Boundary")
        self.assertEqual(h["region"], "Saskatchewan")

    def test_a_label_over_two_lines(self):
        _doc, pg = header_page([
            (100, [(70, "Bottom Hole"), (160, "294.90 m NORTH of surface")]),
            (112, [(61, "Coordinates:"), (160, "OR 692.6 m NORTH of SOUTH")])])
        h = M.read_header([pg])
        self.assertEqual(h.get("bottom_hole_coordinates"), "294.90 m NORTH of surface\nOR 692.6 m NORTH of SOUTH")

    def test_a_value_apart_from_its_label_and_a_label_with_no_colon(self):
        _doc, pg = header_page([
            (100, [(40, "WELL LICENCE NO,"), (200, "12A345"), (300, "UWI:"), (380, "100/01-02-003-04W5/00")])])
        h = M.read_header([pg])
        self.assertEqual(h.get("licence"), "12A345")
        self.assertEqual(h.get("uwi"), "100/01-02-003-04W5/00")

    def test_the_first_label_holds(self):
        _doc, pg = header_page([(100, [(40, "Licence:"), (120, "10H087")]),
                                (300, [(40, "Licence:"), (120, "10H087")])])
        self.assertEqual(M.read_header([pg])["licence"], "10H087")

    def test_a_colon_inside_a_value(self):
        _doc, pg = header_page([(100, [(40, "Operator:"), (120, "Acme Energy Ltd.: Attn. Geology")]),
                                (112, [(40, "Location:"), (120, "Surface: 01-02-3-4W5")])])
        h = M.read_header([pg])
        self.assertEqual(h["operator"], "Acme Energy Ltd.: Attn. Geology")
        self.assertEqual(h["location"], "Surface: 01-02-3-4W5")

    def test_logged_interval_to_in_a_run_of_its_own(self):
        _doc, pg = header_page([(100, [(40, "Logged Interval (m):"), (150, "865.0"), (260, "To:"), (290, "1169.8")])])
        h = M.read_header([pg])
        self.assertTrue(h["logged_interval_top"].startswith("865.0"))
        self.assertTrue(h["logged_interval_bottom"].startswith("1169.8"))


def boxed_log():
    """one log page under header boxes: a "Comments" box, then the header row
    over the columns (boxed, its lines running down into the log), the log
    below with depth labels every 5 m"""
    doc = fitz.open()
    pg = doc.new_page(width=612, height=792)
    pg.draw_rect(fitz.Rect(30, 40, 560, 140), color=(0, 0, 0), width=1)
    pg.insert_text((260, 60), "Comments", fontsize=11)
    pg.insert_text((40, 80), "Drilling Supervisor: Someone", fontsize=11)
    cols = (60.0, 220.0, 256.0, 560.0)
    y_row, y_log = 200.0, 300.0
    for x in cols:
        pg.draw_line((x, y_row), (x, 792), color=(0, 0, 0), width=1)
    pg.draw_line((cols[0], y_row), (cols[-1], y_row), color=(0, 0, 0), width=1)
    pg.draw_line((cols[0], y_log), (cols[-1], y_log), color=(0, 0, 0), width=1)
    pg.insert_text((110, 220), "Data Curves", fontsize=9)
    pg.insert_text((75, 235), "Gamma (API)", fontsize=7, color=(0, 0, 1))
    pg.insert_text((225, 250), "Depth", fontsize=9)
    pg.insert_text((225, 262), "(mKB)", fontsize=9)
    pg.insert_text((350, 255), "Geological Notes", fontsize=9)
    top = 865.0
    d = top
    while (d - top) * PPM + y_log < 780:
        y = y_log + (d - top) * PPM
        pg.insert_text((228, y + 3), "%d" % d, fontsize=7)
        pg.draw_line((cols[0], y), (cols[1], y), color=(0.6, 0.6, 0.6), width=0.5)
        d += 5
    # a gamma line, captioned at the top of the log
    pg.insert_text((cols[0] + 2, y_log + 8), "0", fontsize=6, color=(0, 0, 1))
    pg.insert_text((120, y_log + 8), "Gamma (API)", fontsize=6, color=(0, 0, 1))
    pg.insert_text((cols[1] - 14, y_log + 8), "150", fontsize=6, color=(0, 0, 1))
    pts = [(cols[0] + 40 + 30 * ((i % 7) / 7), y_log + 2 * i) for i in range(int((792 - y_log) / 2) + 1)]
    for a, b in zip(pts, pts[1:]):
        pg.draw_line(a, b, color=(0, 0, 1), width=1.44)
    # the log runs on down a second page
    d0 = top + (792 - y_log) / PPM
    pg = doc.new_page(width=612, height=792)
    for x in cols:
        pg.draw_line((x, 0), (x, 792), color=(0, 0, 0), width=1)
    d = 5 * int(d0 / 5 + 1)
    while (d - d0) * PPM < 780:
        y = (d - d0) * PPM
        pg.insert_text((228, y + 3), "%d" % d, fontsize=7)
        d += 5
    pts = [(cols[0] + 40 + 30 * ((i % 7) / 7), 2 * i) for i in range(397)]
    for a, b in zip(pts, pts[1:]):
        pg.draw_line(a, b, color=(0, 0, 1), width=1.44)
    return doc.tobytes()


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Columns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = M.read(boxed_log(), parts=("tracks", "header", "curves"))

    def test_titles_from_the_header_row_alone(self):
        titles = [t["title"] for t in self.r["tracks"]]
        self.assertEqual(titles, ["Data Curves", "Depth (mKB)", "Geological Notes"])

    def test_what_each_column_holds(self):
        keys = [t["keys"] for t in self.r["tracks"]]
        self.assertIn("curves", keys[0])
        self.assertIn("depth", keys[1])
        self.assertIn("descriptions", keys[2])

    def test_the_log_starts_below_the_header_row(self):
        self.assertAlmostEqual(self.r["depth"]["top"], 865.0, delta=0.15)

    def test_the_header_row_is_not_header(self):
        self.assertNotIn("Data Curves", " ".join(str(v) for v in self.r["header"].values()))

    def test_header_words_split_where_letters_part(self):
        doc = fitz.open()
        pg = doc.new_page(width=300, height=200)
        pg.insert_text((20, 50), "Lithology", fontsize=9)
        pg.insert_text((68, 50), "Grain", fontsize=9)          # straight after, no space
        P = M.Page({"page": 1, "from": 0.0, "to": 10.0, "depth": {"coord": "y", "a": 0.05, "b": 0.0},
                    "across": {"coord": "x", "origin": 0.0, "sign": 1}})
        words = [w[2] for w in M._header_pieces(pg, P, 0.0, 10.0)]
        self.assertIn("Lithology", words)
        self.assertIn("Grain", words)


def frac_like():
    """two pages of a chart: the same column of axis numbers on each"""
    doc = fitz.open()
    for _ in range(2):
        pg = doc.new_page(width=792, height=612)
        for i, v in enumerate(range(0, 100, 10)):
            pg.insert_text((40, 560 - 50 * i), str(v), fontsize=8)
        pg.insert_text((100, 30), "Tr Press (MPa)", fontsize=8, color=(0, 0, 1))
    return doc.tobytes()


@unittest.skipUnless(fitz, "needs PyMuPDF")
class App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pdf = T.printout()
        cls.out = A.read(cls.pdf, "test.pdf")

    def test_a_printout_is_told_from_a_chart(self):
        self.assertTrue(A.looks_like_mudlog(self.pdf)[0])
        self.assertFalse(A.looks_like_mudlog(frac_like())[0])
        self.assertFalse(A.looks_like_mudlog(b"not a pdf")[0])

    def test_the_payload_the_lab_draws(self):
        p = self.out["payload"]
        self.assertEqual(p["source"], "pdf")
        self.assertEqual(p["well"], "TEST 1")
        self.assertEqual({c["name"] for c in p["curves"]}, {"ROP", "Gamma"})
        self.assertEqual(len(p["curves"][0]["values"]), p["rows"])
        self.assertTrue(p["rocks"])
        self.assertTrue(any(s["term"] == "pyrite" for s in p["symbols"]))
        g = next(c for c in p["curves"] if c["name"] == "Gamma")
        self.assertTrue(g["wraps"])                  # it runs past 150 at 1070-1080
        # each scale's ends as they lie on the strip: the views turn it no further
        self.assertTrue(all(c["scale_on_strip"] for c in p["curves"]))

    def test_the_las(self):
        las = self.out["files"]["test.las"].decode()
        self.assertIn("~ASCII DEPT", las)
        rows = [ln for ln in las.split("~ASCII")[1].splitlines()[1:] if ln.strip()]
        self.assertGreater(len(rows), 1000)
        self.assertEqual(len(rows[0].split()), 3)

    def test_a_folder_of_printouts_from_the_command_line(self):
        import contextlib, io, tempfile
        with tempfile.TemporaryDirectory() as d:
            src, out = os.path.join(d, "in"), os.path.join(d, "out")
            os.makedirs(src)
            with open(os.path.join(src, "a.pdf"), "wb") as f:
                f.write(self.pdf)
            with open(os.path.join(src, "chart.PDF"), "wb") as f:
                f.write(frac_like())
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                rc = A.main([src, "-o", out])
            self.assertEqual(rc, 0)
            self.assertEqual(sorted(os.listdir(out)), ["a.from-printout.las"])  # named as Save LAS names it
            with open(os.path.join(out, "a.from-printout.las"), "rb") as f:
                self.assertEqual(f.read(), self.out["files"]["test.las"].replace(b"test.pdf", b"a.pdf"))
            self.assertIn("chart.PDF: passed over", said.getvalue())
            self.assertIn("1 of 2 printouts read", said.getvalue())

    def test_a_chart_reads_as_nothing(self):
        try:
            p = A.read(frac_like(), "chart.pdf")["payload"]
        except ValueError:
            return
        self.assertFalse(p["curves"] or p["rocks"] or p["symbols"])


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Marking(unittest.TestCase):
    def test_a_column_split_by_a_line_of_the_printout(self):
        key = {"printout": {"strip_width_pt": 600}, "tracks": [
            {"title": "Lithology and descriptions", "keys": ["descriptions", "rock"], "x0": 99, "x1": 433,
             "snapped": True}]}
        cand = {"tracks": [{"title": "", "keys": [], "x0": 99, "x1": 257},
                           {"title": "Well Bore Cross Section", "keys": ["rock"], "x0": 257, "x1": 433}]}
        self.assertEqual(K.score_tracks(key, cand)["score"], 1.0)

    def test_untitled_and_unseeable_columns(self):
        key = {"printout": {"strip_width_pt": 612}, "tracks": [
            {"title": "Untitled track", "keys": [], "x0": 152, "x1": 159, "snapped": True},
            {"title": "Untitled track", "keys": [], "x0": 0, "x1": 2, "snapped": True},
            {"title": "Untitled track", "keys": [], "x0": 584.5, "x1": 612, "snapped": True}]}
        cand = {"tracks": [{"title": "Slide / Rotate", "keys": ["directional"], "x0": 152, "x1": 159}]}
        s = K.score_tracks(key, cand)
        self.assertEqual(len(s["tracks"]), 1)
        self.assertEqual(s["score"], 1.0)

    def test_header_label_fields_and_the_uwi(self):
        key = {"header": {"well_id": "100/01-02-003-04W5/00", "well_id_label": "Well Id"}}
        s = K.score_header(key, {"header": {"uwi": "100/01-02-003-04W5/00"}})
        self.assertEqual(s["score"], 1.0)
        self.assertNotIn("well_id_label", s["fields"])

    def test_a_rock_under_the_logs_own_code_is_left_out(self):
        key = {"rocks": [{"top": 0, "base": 10, "rock": "raw:BAKKEN"}, {"top": 10, "base": 20, "rock": "shale"}]}
        cand = {"rocks": [{"top": 0, "base": 20, "rock": "shale"}]}
        self.assertEqual(K.score_rocks(key, cand)["score"], 1.0)

    def test_a_curve_the_printout_does_not_print(self):
        key = T.key()
        key["printout"] = {"log_pages": [{"page": 3}]}
        key["curves"].append(dict(key["curves"][0], name="SCALED MWD GR RT"))
        K.mark_printed(key, T.printout())
        printed = {c["name"]: c["printed"] for c in key["curves"]}
        self.assertEqual(printed, {"ROP": True, "Gamma": True, "SCALED MWD GR RT": False})


@unittest.skipUnless(fitz, "needs PyMuPDF")
class RowShift(unittest.TestCase):
    """a line drawn in steps on a page with coarse grid rows, its step unknown"""

    def steps(self, row, n=60):
        segs, d = [], 1000.0
        for i in range(n):
            L = row * (2 if i % 3 == 0 else 1)             # a row or two long, as 0.2 m readings at 1:480
            p = 0.3 + 0.2 * ((i * 7) % 5) / 5
            segs.append((d, p, d + L, p))
            d += L
        return segs

    def test_a_line_in_steps_on_coarse_rows_is_moved_a_row_deeper(self):
        row = 0.72 / 5.904
        self.assertAlmostEqual(M._row_shift(self.steps(row), row, 0.1, None), row / 0.1)

    def test_not_where_its_step_is_known_the_rows_are_fine_or_the_line_slopes(self):
        row = 0.72 / 5.904
        self.assertEqual(M._row_shift(self.steps(row), row, 0.1, 0.2), 0.0)
        fine = 0.72 / 11.8079
        self.assertEqual(M._row_shift(self.steps(fine), fine, 0.1, None), 0.0)
        sloped = [(1000.0 + 0.2 * i, 0.3, 1000.2 + 0.2 * i, 0.5) for i in range(60)]
        self.assertEqual(M._row_shift(sloped, row, 0.1, None), 0.0)


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Corners(unittest.TestCase):
    """LogViewer draws a corner for each reading half its recorded step
    shallower, on the 0.01 in grid row next above"""

    @staticmethod
    def drawn(step, row, d0, n, shift=0.0):
        import math
        import random
        rnd = random.Random(3)
        reads = [(round(d0 + step * i, 6), rnd.uniform(0.1, 0.9)) for i in range(n)]
        corners = [(math.floor((d - step / 2) / row) * row + shift, p) for d, p in reads]
        segs = [(a, pa, b, pb) for (a, pa), (b, pb) in zip(corners, corners[1:])]
        return reads, segs

    def test_corners_put_back_on_their_readings(self):
        row = 0.72 / 5.904                     # a 1:480 page: a row is 0.122 m
        reads, segs = self.drawn(0.2, row, 1000.0, 200, shift=0.01)
        onto, rec, _how = M._onto_readings(segs, 1000.0, 0.1, row)
        self.assertEqual(rec, 0.2)
        n = int(round(40.0 / 0.1)) + 1
        ser = M._series(M._moved(segs, onto), 1000.0, n, 0.1)
        # (the last 2.5 m, too few corners to fit, is moved half a step only)
        for d, p in reads[5:-15]:
            got = ser[int(round((d - 1000.0) / 0.1))]
            self.assertEqual(len(got), 1)
            self.assertAlmostEqual(got[0], p, places=6)

    def test_a_corner_on_every_row_is_left(self):
        row = 0.72 / 11.8079
        _reads, segs = self.drawn(0.01, row, 1000.0, 3000)
        segs = [s for s in segs if s[2] - s[0] > 1e-6]
        self.assertEqual(M._onto_readings(segs, 1000.0, 0.1, row)[0], {})

    def test_a_line_drawn_in_steps_is_left(self):
        row = 0.72 / 11.8079
        reads, _segs = self.drawn(0.5, row, 1000.0, 100)
        segs = [(d - 0.25, p, d + 0.25, p) for d, p in reads]          # straight down the track
        self.assertEqual(M._onto_readings(segs, 1000.0, 0.1, row)[0], {})

    def test_corners_of_readings_a_step_apart_put_back(self):
        row = 0.72 / 11.8079                   # a 1:240 page: a row is 0.061 m
        # (floored onto the row above, and the page's scale off by about half
        # a row the other way: on the whole half a step up, as in the logs)
        reads, segs = self.drawn(0.1, row, 1000.0, 400, shift=0.028)
        onto, rec, _how = M._onto_readings(segs, 1000.0, 0.1, row)
        self.assertEqual(rec, 0.1)
        ser = M._series(M._moved(segs, onto), 1000.0, 401, 0.1)
        for d, p in reads[5:-5]:
            got = ser[int(round((d - 1000.0) / 0.1))]
            self.assertEqual(len(got), 1)
            self.assertAlmostEqual(got[0], p, places=6)

    def test_corners_of_readings_half_a_metre_apart_put_back(self):
        # five corners in 2.5 m: judged over a longer stretch
        row = 0.72 / 11.8079
        reads, segs = self.drawn(0.5, row, 1000.0, 120)
        onto, rec, _how = M._onto_readings(segs, 1000.0, 0.1, row)
        self.assertEqual(rec, 0.5)
        ser = M._series(M._moved(segs, onto), 1000.0, 601, 0.1)
        for d, p in reads[13:-13]:
            got = ser[int(round((d - 1000.0) / 0.1))]
            self.assertEqual(len(got), 1)
            self.assertAlmostEqual(got[0], p, places=6)

    def test_a_line_with_readings_repeated_put_back(self):
        # many strokes straight down the track (a reading the same as the
        # one before), the line still drawn whole: not a line in steps
        import math
        import random
        rnd = random.Random(5)
        row = 0.72 / 11.8079
        reads, p = [], 0.5
        for i in range(300):
            if rnd.random() > 0.45:
                p = rnd.uniform(0.1, 0.9)
            reads.append((round(1000.0 + 0.2 * i, 6), p))
        corners = [(math.floor((d - 0.1) / row) * row, q) for d, q in reads]
        segs = [(a, pa, b, pb) for (a, pa), (b, pb) in zip(corners, corners[1:])]
        self.assertGreater(sum(1 for sg in segs if sg[1] == sg[3]), 0.3 * len(segs))
        onto, rec, _how = M._onto_readings(segs, 1000.0, 0.1, row)
        self.assertEqual(rec, 0.2)
        ser = M._series(M._moved(segs, onto), 1000.0, 601, 0.1)
        for d, q in reads[15:-15]:
            got = ser[int(round((d - 1000.0) / 0.1))]
            self.assertAlmostEqual(got[0], q, places=6)

    def test_a_tenth_of_a_metre_line_with_readings_repeated_put_back(self):
        # 0.1 m readings on a 1:240 page's 0.061 m rows: strokes a row or
        # two long, many straight down (readings repeated), drawn whole
        import math
        import random
        rnd = random.Random(9)
        row = 0.72 / 11.8079
        reads, p = [], 0.5
        for i in range(400):
            if rnd.random() > 0.5:
                p = rnd.uniform(0.1, 0.9)
            reads.append((round(1000.0 + 0.1 * i, 6), p))
        corners = [(math.floor((d - 0.05) / row) * row + 0.028, q) for d, q in reads]
        segs = [(a, pa, b, pb) for (a, pa), (b, pb) in zip(corners, corners[1:])]
        self.assertIsNone(M._recorded_step(segs))
        onto, rec, _how = M._onto_readings(segs, 1000.0, 0.1, row)
        self.assertEqual(rec, 0.1)
        ser = M._series(M._moved(segs, onto), 1000.0, 401, 0.1)
        for d, q in reads[10:-10]:
            got = ser[int(round((d - 1000.0) / 0.1))]
            self.assertAlmostEqual(got[0], q, places=6)

    def test_a_step_drawn_with_its_jump_across_a_row_is_left(self):
        # each reading a stroke straight down the step, joined to the next
        # by one a row long across the track: drawn whole, but in steps
        import random
        rnd = random.Random(4)
        row = 0.72 / 11.8079
        segs, d, p = [], 1000.0, 0.5
        for i in range(120):
            q = rnd.uniform(0.1, 0.9)
            segs.append((d, p, d + 0.5 - row, p))
            segs.append((d + 0.5 - row, p, d + 0.5, q))
            d, p = d + 0.5, q
        self.assertFalse(M._solid(segs))
        self.assertEqual(M._onto_readings(segs, 1000.0, 0.1, row)[0], {})

    def test_a_metre_line_is_not_put_on_a_finer_step(self):
        # readings every metre on whole metres, the line bent between some
        # (a corner part way along): too many such corners in its stretches
        # to fit them on its own step, but its readings' corners stand on
        # the grid of 0.2 m too, the odd ones fit that by chance
        import math
        import random
        row = 0.72 / 11.8079
        rnd, r2 = random.Random(3), random.Random(5)
        reads = [(1000.0 + i, rnd.uniform(0.1, 0.9)) for i in range(120)]
        corners = [(math.floor((d - 0.5) / row) * row, p) for d, p in reads]
        segs = []
        for (a, pa), (b, pb) in zip(corners, corners[1:]):
            if r2.random() < 0.3:
                f = r2.uniform(0.2, 0.8)
                m, pm = a + f * (b - a), pa + f * (pb - pa) + r2.uniform(-0.05, 0.05)
                segs += [(a, pa, m, pm), (m, pm, b, pb)]
            else:
                segs.append((a, pa, b, pb))
        self.assertEqual(M._recorded_step(segs), 1.0)
        _onto, rec, _how = M._onto_readings(segs, 1000.0, 0.1, row)
        self.assertIn(rec, (None, 1.0))

    def test_the_share_of_readings_past_the_scale(self):
        # (by more than a fiftieth of its width: 0 - 100 then 0 - 1000)
        curve = {"top": 100.0, "step": 0.1, "scale": [[100.0, 0.0, 100.0], [100.4, 0.0, 1000.0]],
                 "values": [50.0, 101.0, 103.0, None, 990.0, 1030.0, -30.0, 500.0]}
        self.assertAlmostEqual(M._past_share(curve), 3 / 7)

    def test_two_corners_on_one_reading_keep_the_line_s_jump(self):
        # a line run out of the track in one row, its corners both put on
        # one reading: the stroke between them is gone from the line, kept
        # as a jump arriving at that reading
        segs = [(99.6, 0.3, 99.654, 0.079), (99.654, 0.079, 99.715, -0.013)]
        onto = {99.6: 99.6, 99.654: 99.8, 99.715: 99.8}
        self.assertEqual(M._moved(segs, onto), [(99.6, 0.3, 99.8, 0.079)])
        jumps = M._jumps(segs, onto)
        self.assertEqual(len(jumps), 1)
        ms = M._moves(jumps, 99.0, 11, 0.1)
        self.assertEqual(ms[8], [(-0.013, 0.079)])



@unittest.skipUnless(fitz, "needs PyMuPDF")
class DashedLine(unittest.TestCase):
    """a line LogViewer draws dashed: its dash ends are no readings"""

    @staticmethod
    def drawn(step, row, d0, n, on=((11, 3), (1, 3))):
        """readings `step` apart, their corners half a step up on the row
        above, places on a 0.007 grid; the line cut into dashes `on` rows
        long with gaps between (dash, gap, dot, gap), split at each corner"""
        import math
        import random
        rnd = random.Random(5)
        q = 0.007
        reads, p = [], 0.5
        for i in range(n):                   # a line wandering across the track
            p = min(0.9, max(0.1, p + rnd.uniform(-0.15, 0.15)))
            reads.append((round(d0 + step * i, 6), round(p / q) * q))
        corners = [(math.floor((d - step / 2) / row + 1e-9) * row, p) for d, p in reads]
        pattern = [x for pair in on for x in pair]
        cut, k, lit, d = [], 0, [], d0 - step
        while d < d0 + step * n:
            cut.append(d)
            lit.append(k % 2 == 0)
            d += pattern[k % len(pattern)] * row
            k += 1
        at = lambda a, b, x: a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0])
        segs = []
        for a, b in zip(corners, corners[1:]):
            xs = sorted({a[0], b[0]} | {c for c in cut if a[0] < c < b[0]})
            for x0, x1 in zip(xs, xs[1:]):
                j = max(i for i, c in enumerate(cut) if c <= x0 + 1e-9)
                if lit[j]:
                    segs.append((x0, a[1] if x0 == a[0] else at(a, b, x0), x1, b[1] if x1 == b[0] else at(a, b, x1)))
        return reads, corners, segs

    @staticmethod
    def short(step, row, n):
        """readings `step` apart drawn in dashes two rows long, three rows
        apart: single strokes, a corner seldom in one; their ends on the
        drawing's grid (a row down the log, 0.007 across)"""
        _reads, _corners, segs = DashedLine.drawn(step, row, 1000.0, n, on=((2, 3),))
        q = 0.007
        g = lambda d: round(d / row) * row
        return [(g(a), round(pa / q) * q, g(b), round(pb / q) * q) for a, pa, b, pb in segs
                if b - a > 1.5 * row]

    def test_the_step_of_a_line_dashed_and_dotted(self):
        row = 0.72 / 11.8079
        _reads, _corners, segs = self.drawn(0.5, row, 1000.0, 300)
        q = 0.007
        g = lambda d: round(d / row) * row
        segs = [(g(a), round(pa / q) * q, g(b), round(pb / q) * q) for a, pa, b, pb in segs]
        S, down = M._dash_step(segs, 1000.0, row)
        self.assertEqual(S, 0.5)
        self.assertAlmostEqual(down, 0.25 + row / 2, delta=row / 2)       # on the row above: half a row more

    def test_its_step_found_from_where_its_dashes_lie(self):
        row = 0.72 / 11.8079
        self.assertEqual(M._dash_step(self.short(0.5, row, 300), 1000.0, row)[0], 0.5)
        self.assertEqual(M._dash_step(self.short(1.0, row, 150), 1000.0, row)[0], 1.0)

    def test_no_step_for_a_line_drawn_whole(self):
        row = 0.72 / 11.8079
        _reads, corners, _segs = self.drawn(0.5, row, 1000.0, 300)
        whole = [(a, pa, b, pb) for (a, pa), (b, pb) in zip(corners, corners[1:])]
        self.assertIsNone(M._dash_step(whole, 1000.0, row))

    def test_not_a_step_its_bends_sit_off_of(self):
        # readings a fifth of a step off whole steps from 0 m: the line
        # bends that far from where LogViewer bends one recorded at the step
        row = 0.72 / 11.8079
        _reads, _corners, segs = self.drawn(0.5, row, 1000.1, 300)
        q = 0.007
        g = lambda d: round(d / row) * row
        segs = [(g(a), round(pa / q) * q, g(b), round(pb / q) * q) for a, pa, b, pb in segs]
        self.assertNotEqual((M._dash_step(segs, 1000.0, row) or (None,))[0], 0.5)



@unittest.skipUnless(fitz, "needs PyMuPDF")
class CoarseRows(unittest.TestCase):
    """0.2 m readings on a page whose grid rows are coarser than half that"""

    @staticmethod
    def line(row, n=400):
        import math
        import random
        rnd = random.Random(7)
        corners, p = [], 0.5
        for i in range(n):
            p = min(0.9, max(0.1, p + rnd.uniform(-0.1, 0.1)))
            corners.append((math.floor((1000.0 + 0.2 * i - 0.1) / row + 1e-9) * row, p))
        return [(a, pa, b, pb) for (a, pa), (b, pb) in zip(corners, corners[1:]) if b - a > 1e-9]

    def test_its_step_from_its_strokes_lengths_on_the_whole(self):
        for row in (0.72 / 4.7254, 0.72 / 5.904):          # 1:600 and 1:480
            self.assertEqual(M._coarse_step(self.line(row), row), 0.2)

    def test_not_on_fine_rows_nor_for_a_line_drawn_in_steps(self):
        self.assertIsNone(M._coarse_step(self.line(0.72 / 11.8079), 0.72 / 11.8079))
        row = 0.72 / 4.7254
        steps = [(a, pa, b, pa) for a, pa, b, _pb in self.line(row)]
        self.assertIsNone(M._coarse_step(steps, row))


if __name__ == "__main__":
    unittest.main()
