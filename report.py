"""Izvjestaj modela za sljedece kolo (v0.5).
Poziv:  python3 -I model/report.py [--gw N] [--n 10000] [--no-odds] [--seed 11] [--deficit D] [--nt 2500] [--par '{"SIGMA":0.5}']
Kadrovi: squads.json (JA rucno; STIPE/SRBI automatski iz data/entries ako postoje, inace iz squads.json)
Ako data/entries/{KLJUC}.json ima picks za ciljano kolo (nakon roka), simulira se STVARNA postava (XI, klupa, kapetan, VC, chip), bez optimizacije.
Prije roka STIPE je 'empirijski rival' (postava iz proslog kola, kapetan mix 35% template / 30% zadnji strijelac / 35% softmax EP, chip 3xc po rasporedu); optimalni rival ide kao sekundarni redak.
"""
import json, sys, os, statistics as st, math, argparse, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core as M
ap = argparse.ArgumentParser(); ap.add_argument('--gw', type=int); ap.add_argument('--n', type=int, default=10000); ap.add_argument('--no-odds', action='store_true'); ap.add_argument('--seed', type=int, default=11)
ap.add_argument('--deficit', type=float, help='rucno zadan zaostatak JA za STIPE u ligi (inace iz data/entries)'); ap.add_argument('--nt', type=int, default=2500, help='broj simulacija za pretragu transfera (top 8 se racuna na svih N)')
ap.add_argument('--par', default='{}', help='JSON prepravke PAR_DEFAULT, npr. {"MINS":0,"SIGMA":0}')
A = ap.parse_args()
b = M.load_bootstrap(); E = b['elements']; T, TID = M.teams(b)
gw = A.gw or next(e['id'] for e in b['events'] if e['is_next'])
games = max(M.games_played(b), gw - 1)        # bootstrap 'finished' kasni (bonusi), pa je games_played moze podcijeniti broj odigranih kola
FX = M.fixtures(gw, b); FX2 = M.fixtures(gw + 1, b)
LAM = None if A.no_odds else M.lam_from_odds(gw, b)
LAM2 = None if A.no_odds else M.lam_from_odds(gw + 1, b)
PAR = dict(M.PAR_DEFAULT, **json.loads(A.par)); PAR['N'] = A.n
MM = M.minutes_model(gw, b) if PAR.get('MINS') else None
MM2 = M.minutes_model(gw + 1, b) if (PAR.get('MINS') and FX2) else None
PL, lam, sims, avg = M.run(b, games, FX, LAM=LAM, seed=A.seed, MM=MM, **PAR)
sims2 = M.run(b, games, FX2, LAM=LAM2, seed=A.seed + 1, MM=MM2, **{**PAR, 'N': 4000})[2] if FX2 else None
N = len(sims); POS = {1: 'GK', 2: 'DEF', 3: 'MID', 4: 'FWD'}
price = {e['id']: e['now_cost'] / 10 for e in E}; own = {e['id']: float(e['selected_by_percent']) for e in E}
byid = {e['id']: e for e in E}
posd = {pid: p['pos'] for pid, p in PL.items()}
MV = sims.mins
def byname(n, t): return next(e['id'] for e in E if e['web_name'] == n and T[e['team']] == t)
def _means(S): return {pid: sum(s[pid] for s in S) / len(S) for pid in PL}
EPM = _means(sims); EPM2 = _means(sims2) if sims2 else None
_pc = {}
def ep(pid, S=None):
    S = sims if S is None else S
    k = (id(S), pid)
    if k not in _pc:
        v = sorted(s[pid] for s in S); n = len(v); _pc[k] = (sum(v) / n, v[n // 10], v[9 * n // 10])
    return _pc[k]
def tp(order, cap, vc, i, chip=None, S=None):
    S = sims if S is None else S
    return M.team_points(order, posd, cap, vc, S[i], S.mins[i], chip)
def pct(v, q): v = sorted(v); return v[min(len(v) - 1, int(len(v) * q))]
def best_xi(pool, EPf):
    best = None
    for gk in pool['GK']:
        for nd in (3, 4, 5):
            for nm in (2, 3, 4, 5):
                nf = 10 - nd - nm
                if nf < 1 or nf > 3: continue
                D = sorted(pool['DEF'], key=lambda p: -EPf[p])[:nd]; Mi = sorted(pool['MID'], key=lambda p: -EPf[p])[:nm]; F = sorted(pool['FWD'], key=lambda p: -EPf[p])[:nf]
                if len(D) < nd or len(Mi) < nm or len(F) < nf: continue
                xi = [gk] + D + Mi + F; t = sum(EPf[p] for p in xi)
                if best is None or t > best[0]: best = (t, xi, f"{nd}-{nm}-{nf}")
    return best
def opt_order(pool, EPf):
    """(EP bez C, XI, formacija, order[15], klupa) za EP-optimalnu postavu; klupa = GK rezerva pa ostali po EP"""
    tot, xi, form = best_xi(pool, EPf); allp = sum(pool.values(), []); bench = [p for p in allp if p not in xi]
    gkb = [p for p in bench if posd[p] == 1]; outf = sorted([p for p in bench if posd[p] != 1], key=lambda p: -EPf[p])
    return tot, xi, form, xi + gkb + outf, gkb + outf
def vc_for(xi, c, EPf):
    return max((p for p in xi if p != c), key=lambda p: EPf[p])
def avail(p): return PL[p]['p_start'] > 0
def fix_unavail(order):
    """prije roka: igrac koji sigurno ne igra (ozlijeden/suspendiran) mijenja se prvim valjanim s klupe (kao sto bi menadzer ucinio)"""
    order = list(order)
    for j in range(11):
        p = order[j]
        if avail(p): continue
        for k in range(11, 15):
            q = order[k]
            if not avail(q) or (posd[q] == 1) != (posd[p] == 1): continue
            if posd[q] != 1:
                xi = order[:11]; xi[j] = q; c = {d: sum(1 for x in xi if posd[x] == d) for d in (2, 3, 4)}
                if c[2] < 3 or c[3] < 2 or c[4] < 1: continue
            order[j], order[k] = q, p; break
    return order
# ---------- kadrovi ----------
SQ = json.load(open(os.path.join(M.ROOT, 'squads.json')))
ENT = {}
for name in SQ:
    f = os.path.join(M.D, 'entries', f'{name}.json')
    if os.path.exists(f): ENT[name] = json.load(open(f))
def picks_of(name, g):
    pk = ENT.get(name, {}).get('picks', {}).get(str(g))
    return pk if pk and pk.get('picks') else None
def actual_team(name, g):
    """stvarna postava iz picks: order (po position), kapetan, VC, chip"""
    pk = picks_of(name, g)
    if not pk or any(p['element'] not in PL for p in pk['picks']): return None
    pp = sorted(pk['picks'], key=lambda p: p['position']); order = [p['element'] for p in pp]
    return dict(order=order, cap=next(p['element'] for p in pp if p['is_captain']), vc=next(p['element'] for p in pp if p['is_vice_captain']), chip=pk.get('active_chip'),
                eh=pk.get('entry_history', {}))
def squad_from_entry(name, g):
    for gg in (g, g - 1):
        pk = picks_of(name, gg)
        if pk:
            pool = {'GK': [], 'DEF': [], 'MID': [], 'FWD': []}
            for p in pk['picks']:
                if p['element'] in PL: pool[POS[posd[p['element']]]].append(p['element'])
            eh = pk.get('entry_history', {})
            return pool, dict(bank=eh.get('bank', 0) / 10, gw=gg, chip=pk.get('active_chip'))
    return None, None
def squad_from_names(sq):
    return {k: [byname(n, t) for n, t in v] for k, v in sq.items() if k in ('GK', 'DEF', 'MID', 'FWD')}
squads = {}
for name, sq in SQ.items():
    pool, info = (None, None)
    if sq.get('auto', True): pool, info = squad_from_entry(name, gw)
    if pool is None: pool = squad_from_names(sq); info = dict(bank=sq.get('bank', 0), gw=None, chip=None)
    squads[name] = (pool, dict(info, ft=sq.get('ft', 1), bank=sq.get('bank', info['bank'])))
def chips_used(name): return [c['name'] for c in ENT.get(name, {}).get('history', {}).get('chips', [])]
# zaostatak u ligi
def total_of(name):
    e = ENT.get(name)
    if not e: return None, None
    s = e.get('summary', {}).get('summary_overall_points')
    if s is not None: return s, 'summary'
    cur = e.get('history', {}).get('current', [])
    return (cur[-1]['total_points'], f"history GW{cur[-1]['event']}") if cur else (None, None)
(tja, sja), (tst, sst) = total_of('JA'), total_of('STIPE')
if A.deficit is not None: DEF_, DEF_SRC = A.deficit, '--deficit'
elif tja is not None and tst is not None: DEF_, DEF_SRC = tst - tja, f'JA {tja}, STIPE {tst} ({sja})'
else: DEF_, DEF_SRC = None, None
# TC hazard za STIPE iz rivals_report (kumulativno: GW13 .08, GW15 .26, GW17 .48, GW19 .80; linearna interpolacija)
CUM = {12: 0.0, 13: 0.08, 15: 0.26, 17: 0.48, 19: 0.80}
def cum_tc(g):
    if g <= 12: return 0.0
    if g >= 19: return CUM[19]
    ks = sorted(CUM); lo = max(k for k in ks if k <= g); hi = min(k for k in ks if k >= g)
    return CUM[lo] if lo == hi else CUM[lo] + (CUM[hi] - CUM[lo]) * (g - lo) / (hi - lo)
def tc_hazard(g):
    if g < 13 or g > 19: return 0.0
    c0, c1 = cum_tc(g - 1), cum_tc(g); return (c1 - c0) / (1 - c0)
# ---------- izvjestaj ----------
src = 'kladionica' if LAM else 'xG model'
print(f"GW{gw} | snimka {os.path.basename(os.readlink(os.path.join(M.D,'bootstrap','latest.json'))) if os.path.islink(os.path.join(M.D,'bootstrap','latest.json')) else 'latest'} | lambda: {src} | N={N} | model v0.5 PAR={ {k: v for k, v in PAR.items() if k != 'N'} }")
print("lambda:")
for th, ta, lh, la in sims.matches:
    print(f"  {T[th]}-{T[ta]} {lh:.2f}:{la:.2f}  CS {T[th]} {math.exp(-la):.0%} / {T[ta]} {math.exp(-lh):.0%}")
R = {}
def show_team(name, tag, order, cap, vc, chip, form=None, extra=''):
    xi = order[:11]; bench = order[11:]
    v = [tp(order, cap, vc, i, chip) for i in range(N)]; vs = sorted(v)
    print(f"\n##### {tag}: {form + ', ' if form else ''}EP tim s C (autosub, VC) {st.mean(v):.1f} [{vs[N//10]}-{vs[9*N//10]}]{(' | chip ' + chip) if chip else ''}{extra}")
    for p in xi:
        m, lo, hi = ep(p); t_ = ' (C)' if p == cap else (' (VC)' if p == vc else '')
        nxt = f" | GW+1 {ep(p, sims2)[0]:.1f}" if sims2 else ''
        flag = '' if PL[p]['p_raw'] >= 0.9 else f" P(start)={PL[p]['p_start']:.0%}"
        mm = PL[p]['mps'] if not MM else None
        print(f"  {POS[posd[p]]:3s} {PL[p]['name']:14s} {T[PL[p]['team']]} vs {T[lam[PL[p]['team']][2]]}  {m:4.1f} [{lo}-{hi}]{flag}{nxt}{t_}")
    print("  klupa (redom):", ', '.join(f"{PL[p]['name']} {EPM[p]:.1f}" + (f" ({PL[p]['p_start']:.0%})" if PL[p]['p_raw'] < 0.9 else '') for p in bench), f"| zbroj {sum(EPM[p] for p in bench):.1f}")
    return v
for name, (pool, info) in squads.items():
    act = actual_team(name, gw)
    allp = sum(pool.values(), [])
    if act:
        R[name] = dict(mode='actual', order=act['order'], cap=act['cap'], vc=act['vc'], chip=act['chip'], pool=pool, info=info, allp=act['order'])
        R[name]['v'] = show_team(name, f"{name} (STVARNA postava GW{gw} iz picks)", act['order'], act['cap'], act['vc'], act['chip'], extra=f" | banka {info['bank']}")
        continue
    tot, xi, form, order, benchl = opt_order(pool, EPM)
    caps = []
    for c in xi:
        vc = vc_for(xi, c, EPM); v = sorted(tp(order, c, vc, i) for i in range(N)); caps.append((st.mean(v), v[N // 10], v[9 * N // 10], st.mean(v[:N // 10]), c))
    caps.sort(reverse=True); C = caps[0][4]; VC = vc_for(xi, C, EPM)
    src_sq = f"kadar iz GW{info['gw']}" if info.get('gw') else 'kadar iz squads.json'
    R[name] = dict(mode='opt', order=order, cap=C, vc=VC, chip=None, pool=pool, info=info, allp=allp, caps=caps, xi=xi, benchl=benchl, EP1=EPM, form=form)
    R[name]['v'] = show_team(name, f"{name} ({src_sq}, FT={info['ft']}, banka {info['bank']}; EP-optimalna postava)", order, C, VC, None, form=form, extra=f" | EP bez C {tot:.1f}")
    print("  kapetan:", '; '.join(f"{PL[c]['name']} {m:.1f} [{lo}-{hi}] CVaR {cv:.1f}" for m, lo, hi, cv, c in caps[:4]))
# ---------- STIPE: empirijski rival (samo prije roka) ----------
EMP = None
if 'STIPE' in R and R['STIPE']['mode'] == 'opt':
    prev = None
    for g_ in range(gw - 1, 0, -1):
        prev = actual_team('STIPE', g_)
        if prev: break
    if prev:
        order = fix_unavail(prev['order']); xi = order[:11]
        rng = random.Random(A.seed + 7)
        tmpl = max(xi, key=lambda p: own[p]); last = max(xi, key=lambda p: (byid[p]['event_points'], EPM[p]))
        wsm = [math.exp(EPM[p] / 1.0) for p in xi]
        tmpl2 = max((p for p in xi if p != tmpl), key=lambda p: own[p])
        h = tc_hazard(gw) if '3xc' not in chips_used('STIPE') else 0.0
        capc = {}; rv = []
        for i in range(N):
            u = rng.random()
            c = tmpl if u < 0.35 else (last if u < 0.65 else rng.choices(xi, wsm)[0])
            vc = tmpl if c != tmpl else tmpl2
            chip = '3xc' if rng.random() < h else None
            capc[c] = capc.get(c, 0) + 1; rv.append(tp(order, c, vc, i, chip))
        EMP = dict(order=order, v=rv, h=h, capc=capc, tmpl=tmpl, last=last, from_gw=g_)
        vs = sorted(rv)
        print(f"\n##### STIPE EMPIRIJSKI RIVAL (XI i klupa iz GW{g_} bez EP-optimizacije; kapetan 35% template {PL[tmpl]['name']} / 30% zadnji strijelac {PL[last]['name']} / 35% softmax EP tau=1): "
              f"EP tim {st.mean(rv):.1f} [{vs[N//10]}-{vs[9*N//10]}]")
        print("  XI:", ', '.join(f"{PL[p]['name']} {EPM[p]:.1f}" for p in xi), "| klupa:", ', '.join(f"{PL[p]['name']} {EPM[p]:.1f}" for p in order[11:]), f"| zbroj klupe {sum(EPM[p] for p in order[11:]):.1f}")
        print("  kapetan u simulaciji:", ', '.join(f"{PL[c]['name']} {k/N:.0%}" for c, k in sorted(capc.items(), key=lambda x: -x[1])[:5]))
        opt_v = R['STIPE']['v']
        print(f"  EP optimalne postave za usporedbu {st.mean(opt_v):.1f} -> ocekivani gubitak od ne-optimizacije {st.mean(opt_v) - st.mean(rv):.1f}")
        if h > 0 or gw <= 19:
            print(f"  P(Triple Captain ovo kolo) = {h:.1%}" + (" (hazard iz kumulativnog rasporeda rivals_report: GW13 8%, GW15 26%, GW17 48%, GW19 80%, linearna interpolacija)" if '3xc' not in chips_used('STIPE') else " (3xc je vec iskoristen)"))
        else: print("  P(Triple Captain ovo kolo): raspored vrijedi samo za GW13-19 (prva polovica sezone)")
me = 'JA'
mine = R[me]['v']
for nm in R:
    if nm == me: continue
    if nm == 'STIPE' and EMP:
        diff = [a - b_ for a, b_ in zip(mine, EMP['v'])]
        print(f"\n{me} - {nm} (empirijski rival): {st.mean(diff):+.1f}  P({me}>{nm})={sum(1 for x in diff if x > 0)/N:.0%}")
        diff = [a - b_ for a, b_ in zip(mine, R[nm]['v'])]
        print(f"{me} - {nm} (optimalni rival, sekundarno): {st.mean(diff):+.1f}  P({me}>{nm})={sum(1 for x in diff if x > 0)/N:.0%}")
        continue
    diff = [a - b_ for a, b_ in zip(mine, R[nm]['v'])]
    print(f"\n{me} - {nm}{' (stvarna postava)' if R[nm]['mode'] == 'actual' else ''}: {st.mean(diff):+.1f}  P({me}>{nm})={sum(1 for x in diff if x > 0)/N:.0%}")
RV = EMP['v'] if EMP else (R['STIPE']['v'] if 'STIPE' in R else None)       # rival u 'LOV NA STIPU'
RVL = 'STIPE (empirijski)' if EMP else ('STIPE (stvarna postava)' if 'STIPE' in R and R['STIPE']['mode'] == 'actual' else 'STIPE (optimalni)')
def chase(v):
    d = [a - b_ for a, b_ in zip(v, RV)]; ds = sorted(d); n = len(d)
    return st.mean(d), ds[n // 10], sum(1 for x in d if x > 0) / n, (sum(1 for x in d if x >= DEF_) / n if DEF_ is not None else float('nan'))
# ---------- kapetan vs STIPE ----------
J = R[me]
if RV and J['mode'] == 'opt':
    xi = J['xi']; order = J['order']; rows_c = []
    for c in xi:
        vc = vc_for(xi, c, EPM); v = [tp(order, c, vc, i) for i in range(N)]; md, p10, ps, pd = chase(v)
        rows_c.append(dict(c=c, ep=st.mean(v), md=md, p10=p10, ps=ps, pd=pd))
    print(f"\n##### KAPETAN vs {RVL} (JA postava ostaje, mijenja se samo kapetan; VC = najbolji EP od ostalih)")
    print("  kapetan         EP tim   diffS   P10(diff)  P(JA>S)")
    for r in sorted(rows_c, key=lambda r: -r['ep'])[:6]:
        print(f"  {PL[r['c']]['name']:14s} {r['ep']:6.1f}  {r['md']:+6.1f}  {r['p10']:+8.0f}   {r['ps']:6.1%}")
else: rows_c = []
# transferi
ft, bank = J['info']['ft'], J['info']['bank']
trans = []
if J['mode'] == 'opt':
    allp = J['allp']; pool = J['pool']
    print(f"\n##### TRANSFERI (FT={ft}, banka {bank}, kazna {'-4' if ft == 0 else '0'}; pretraga na {min(N, A.nt)} simulacija, top 8 na svih {N})")
    base_tot = st.mean(mine); sell = SQ[me].get('sell', {}); rows = []; NT = min(N, A.nt)
    def new_team(out, e):
        newpool = {k: [p for p in v if p != out] + ([e['id']] if k == POS[e['element_type']] else []) for k, v in pool.items()}
        t2, xi2, f2, order2, _ = opt_order(newpool, EPM)
        cap2 = max(xi2, key=lambda p: EPM[p]); return order2, cap2, vc_for(xi2, cap2, EPM)
    for out in allp:
        sp = sell.get(PL[out]['name'], price[out]); budget = bank + sp
        cands = [e for e in E if e['element_type'] == posd[out] and e['id'] in PL and e['id'] not in allp and e['minutes'] > 300 and e['status'] == 'a' and price[e['id']] <= budget]
        for e in cands:
            if sum(1 for p in allp if PL[p]['team'] == e['team'] and p != out) >= 3: continue
            order2, cap2, vc2 = new_team(out, e)
            g1 = sum(tp(order2, cap2, vc2, i) for i in range(NT)) / NT - sum(mine[:NT]) / NT
            g2 = (EPM2[e['id']] - EPM2[out]) if sims2 else 0
            rows.append((g1 + g2 - (4 if ft == 0 else 0), g1, g2, out, e))
    rows.sort(key=lambda r: -r[0])
    print("  (dobitak u postavi ovo kolo + razlika EP sljedece kolo - kazna; diffS = E[JA-STIPE] nakon transfera, P10 = 10. percentil razlike, S = P(JA>STIPE))")
    print(f"  {'transfer':32s}  neto   GW   GW+1   diffS  P10   S     P(>=D)")
    for r in rows[:8]:
        order2, cap2, vc2 = new_team(r[3], r[4]); v = [tp(order2, cap2, vc2, i) for i in range(N)]
        if RV: md, p10, ps, pd = chase(v)
        else: md = p10 = ps = pd = float('nan')
        gfull = st.mean(v) - base_tot
        trans.append(dict(label=f"{PL[r[3]]['name']} -> {r[4]['web_name']} {T[r[4]['team']]} {price[r[4]['id']]:.1f}", net=gfull + r[2] - (4 if ft == 0 else 0), g1=gfull, g2=r[2], md=md, p10=p10, ps=ps, pd=pd))
        t_ = trans[-1]
        print(f"  {t_['label']:32s} {t_['net']:+5.1f} {t_['g1']:+5.1f} {t_['g2']:+5.1f}  {md:+6.1f} {p10:+5.0f}  {ps:5.1%}  {pd:6.2%}")
else:
    print(f"\n##### TRANSFERI: preskoceno (JA postava za GW{gw} je vec zakljucena; pokreni s --gw {gw + 1})")
EP1 = EPM
bench = J['order'][11:]
print(f"\n##### BENCH BOOST: klupa GW{gw} = {sum(EP1[p] for p in bench):.1f}" + (f" | GW{gw+1} = {sum(EPM2[p] for p in bench):.1f}" if sims2 else '') + f" | EP tima s BB (svih 15, bez autosuba) {st.mean([tp(J['order'], J['cap'], J['vc'], i, 'bboost') for i in range(N)]):.1f}")
# ---------- lov na Stipu ----------
if RV:
    print(f"\n##### LOV NA STIPU: rival = {RVL}; D = zaostatak u ligi = {DEF_:+.0f}" + (f" ({DEF_SRC})" if DEF_SRC else '') if DEF_ is not None else f"\n##### LOV NA STIPU: rival = {RVL}; zaostatak nepoznat")
    print("  P(JA-S>=D) = vjerojatnost da u OVOM kolu nadoknadim cijeli zaostatak; P(JA>S) = da pobijedim u kolu. Isti uzorci (zajednicki slucajni brojevi).")
    print(f"  MC standardna greska pojedine vjerojatnosti ~ {100 * math.sqrt(0.15 * 0.85 / N):.2f} p.b. (P>=D) / {100 * math.sqrt(0.25 / N):.2f} p.b. (P>S); razlike manje od toga su sum.")
    if rows_c:
        print("  KAPETAN (rang po P(>=D); u zagradi rang po EP tima):")
        rk_ep = {r['c']: i + 1 for i, r in enumerate(sorted(rows_c, key=lambda r: -r['ep']))}
        for r in sorted(rows_c, key=lambda r: (-r['pd'], -r['ps']))[:6]:
            print(f"    {PL[r['c']]['name']:14s} P(>=D) {r['pd']:6.2%}  P(JA>S) {r['ps']:5.1%}  EP tim {r['ep']:5.1f} (EP-rang {rk_ep[r['c']]})  diffS {r['md']:+.1f}")
    if trans:
        print("  TRANSFER + najbolji kapetan (rang po P(>=D)):")
        for t_ in sorted(trans, key=lambda t_: (-t_['pd'], -t_['ps']))[:8]:
            print(f"    {t_['label']:32s} P(>=D) {t_['pd']:6.2%}  P(JA>S) {t_['ps']:5.1%}  neto EP {t_['net']:+5.1f}  diffS {t_['md']:+.1f}")
# iznenadjenje
def haul(pid):
    v = [s[pid] for s in sims]; n = len(v); return sum(1 for x in v if x >= 10) / n, sum(1 for x in v if x >= 7) / n, sorted(v)[int(n * .9)]
print("\n##### IZNENADJENJE KOLA - liga (vlasnistvo <10%, P(start)>=80%), po P(10+)")
for p in sorted([p for p in PL if own[p] < 10 and PL[p]['p_raw'] >= 0.8], key=lambda p: -haul(p)[0])[:8]:
    h10, h7, p90 = haul(p); print(f"  {PL[p]['name']:14s} {T[PL[p]['team']]} vs {T[lam[PL[p]['team']][2]]} {price[p]:4.1f} own {own[p]:4.1f}%  EP {ep(p)[0]:.1f}  P(7+) {h7:.0%}  P(10+) {h10:.0%}  P90 {p90}")
print("\n##### IZNENADJENJE KAO KAPETAN - moja postava, po P(10+)")
for p in sorted(J['order'][:11], key=lambda p: -haul(p)[0])[:5]:
    h10, h7, p90 = haul(p); vc = vc_for(J['order'][:11], p, EPM); v = sorted(tp(J['order'], p, vc, i, J['chip']) for i in range(N))
    print(f"  {PL[p]['name']:14s} EP {EPM[p]:.1f}  P(7+) {h7:.0%}  P(10+) {h10:.0%}  P90 {p90} | tim s njim kao C: {st.mean(v):.1f} [{v[N//10]}-{v[9*N//10]}]")
# upozorenja: zuti kartoni (prag 5 do GW19, 10 do GW32, 15 do GW38)
thr = 5 if gw <= 19 else (10 if gw <= 32 else 15)
allj = R[me]["allp"]
warn = [byid[p] for p in allj if byid[p]['yellow_cards'] == thr - 1]
if warn: print("\n##### UPOZORENJE: jedan zuti do suspenzije:", ', '.join(e['web_name'] for e in warn))
