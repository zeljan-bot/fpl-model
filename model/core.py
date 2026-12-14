"""FPL model v0.6 – jezgra. Podaci: data/bootstrap/*.json (sluzbeni FPL), data/fixtures.json, data/odds/*.json"""
import json, os, random, statistics as st, math, datetime as dt, glob
from array import array
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, 'data')
# 2026-11-30: backtest GW3-11 (walk-forward, N=2000, bez kladionica; GW12 iskljucen jer bonusi nisu potvrdjeni): SUBP 0.5 -> 0.3 (LL svih igraca -1.601 -> -1.407, bias svih +0.17 -> -0.04),
# SCALE/HOME/AWAY/K/KP/GKB nepromijenjeni (unutar sumova); v0.5 dodaje MINS (empirijski minute), ASTFIX+ASTR (asist ~0.094 po starteru), GCFIX, SIGMA (zajednicki sum lambde, uskladjen s pokrivenoscu ansambla XI)
PAR_DEFAULT = dict(SCALE=0.87, HOME=1.05, AWAY=0.95, K=4, KP=450, GKB=True, SUBP=0.3, MINS=1, ASTFIX=1, GCFIX=1, SIGMA=0.5, ASTR=0.85,
               SIGO=0.1, POSCAL=1, GKSUB=0.03, BONK=0.75)
# v0.6 (2026-12-14, walk-forward GW7-14 dijagnostika po komponentama): SIGO = SIGMA samo za utakmice s lambdom iz kladionica (tecaj vec nosi informaciju; SIGMA 0.5 napuhavao P(CS) 0.25->0.30 i disperziju golova 0.9->1.4);
# POSCAL = xg90/xa90 po poziciji skaliran omjerom goals/xG i assists/xA iz kumulativa snimke (DEF golovi ~0.7 xG, FWD asist ~2.8 xA; shrinkage 20); GKSUB = P(ulaska s klupe) za GK umjesto SUBP;
# BONK = vjerojatnost da se bonus uopce dodijeli (FPL dijeli tocno 6 bon-bodova po utakmici, model je davao ~8.9 -> BONK ~ 0.75 (walk-forward GW7-14, LOGO 0.74-0.76))

def load_bootstrap(path=None):
    return json.load(open(path or os.path.join(D, 'bootstrap', 'latest.json')))
def snapshots():
    out = []
    for f in sorted(glob.glob(os.path.join(D, 'bootstrap', '[0-9]*.json'))):
        b = os.path.basename(f); t = dt.datetime.strptime(b[:13], '%Y%m%d-%H%M').replace(tzinfo=dt.timezone.utc)
        out.append((t, f))
    return out
def snapshot_before(t):
    c = [p for tt, p in snapshots() if tt < t]
    return c[-1] if c else None
def teams(b):
    T = {t['id']: t['short_name'] for t in b['teams']}; return T, {v: k for k, v in T.items()}
def deadlines(b):
    return {e['id']: dt.datetime.fromisoformat(e['deadline_time'].replace('Z', '+00:00')) for e in b['events']}
def fixtures(gw, b):
    """[(h_short, a_short, hs, as, finished, kickoff)] za kolo gw iz data/fixtures.json"""
    T, _ = teams(b); fx = json.load(open(os.path.join(D, 'fixtures.json')))
    return [(T[f['team_h']], T[f['team_a']], f['team_h_score'], f['team_a_score'], f['finished'], f['kickoff_time']) for f in fx if f['event'] == gw]
def games_played(b):
    """broj odigranih kola prije sljedeceg roka (za normalizaciju xG po utakmici)"""
    return sum(1 for e in b['events'] if e['finished'])

def lam_from_odds(gw, b, path=None):
    """lambda iz tecajeva (Pinnacle ako postoji, inace medijan kladionica). Vraca {short:(lf,la)} ili None."""
    path = path or os.path.join(D, 'odds', 'latest.json')
    if not os.path.exists(path): return None
    o = json.load(open(path))['events']
    NAME = {'Arsenal':'ARS','Aston Villa':'AVL','Bournemouth':'BOU','Brentford':'BRE','Brighton and Hove Albion':'BHA','Chelsea':'CHE',
            'Coventry City':'COV','Crystal Palace':'CRY','Everton':'EVE','Fulham':'FUL','Hull City':'HUL','Ipswich Town':'IPS','Leeds United':'LEE',
            'Liverpool':'LIV','Manchester City':'MCI','Manchester United':'MUN','Newcastle United':'NEW','Nottingham Forest':'NFO','Sunderland':'SUN',
            'Tottenham Hotspur':'TOT','Burnley':'BUR','West Ham United':'WHU','Wolverhampton Wanderers':'WOL','Leicester City':'LEI','Southampton':'SOU'}
    fx = {(h, a) for h, a, *_ in fixtures(gw, b)}
    out = {}
    for ev in o:
        h, a = NAME.get(ev['home_team']), NAME.get(ev['away_team'])
        if (h, a) not in fx: continue
        bk = {x['key']: x for x in ev['bookmakers']}
        src = [bk['pinnacle']] if 'pinnacle' in bk else list(bk.values())
        ph = pd = pa = 0; pov = 0; line = 0; n1 = n2 = 0
        for x in src:
            m = {mm['key']: mm for mm in x['markets']}
            if 'h2h' in m:
                pr = {oc['name']: oc['price'] for oc in m['h2h']['outcomes']}
                inv = {k: 1 / v for k, v in pr.items()}; s = sum(inv.values())
                ph += inv[ev['home_team']] / s; pd += inv['Draw'] / s; pa += inv[ev['away_team']] / s; n1 += 1
            if 'totals' in m:
                oc = {z['name']: z for z in m['totals']['outcomes']}
                if 'Over' in oc and 'Under' in oc:
                    io, iu = 1 / oc['Over']['price'], 1 / oc['Under']['price']; pov += io / (io + iu); line += oc['Over']['point']; n2 += 1
        if not n1: continue
        ph, pd, pa = ph / n1, pd / n1, pa / n1
        if n2: pov, line = pov / n2, line / n2
        else: pov, line = 0.5, 2.5
        lh, la = fit_lambda(ph, pd, pa, line, pov)
        out[h] = (lh, la); out[a] = (la, lh); out[(h, a)] = (lh, la)   # kljuc (h,a) zbog dvostrukih kola
    return out or None

def _pois(k, l): return math.exp(-l) * l ** k / math.factorial(k)
def _probs(lh, la):
    ph = pd = pa = 0.0
    for i in range(10):
        for j in range(10):
            p = _pois(i, lh) * _pois(j, la)
            if i > j: ph += p
            elif i == j: pd += p
            else: pa += p
    return ph, pd, pa
def _p_over(lh, la, line):
    lt = lh + la
    def half(x): n = int(math.floor(x)); return 1 - sum(_pois(k, lt) for k in range(n + 1))
    def whole(x): n = int(x); po = 1 - sum(_pois(k, lt) for k in range(n + 1)); pp = _pois(n, lt); return po / (1 - pp)
    f = lambda x: whole(x) if abs(x - round(x)) < 1e-9 else half(x)
    if abs(line * 4 - round(line * 4)) < 1e-9 and abs(line * 2 - round(line * 2)) > 1e-9:
        lo = math.floor(line * 2) / 2; return 0.5 * (f(lo) + f(lo + 0.5))
    return f(line)
def fit_lambda(ph, pd, pa, line, pov):
    best = None
    for lt in [x / 50 for x in range(75, 225)]:        # ukupno 1.5-4.5, korak 0.02
        for d in [x / 50 for x in range(-100, 101)]:   # razlika -2..2
            lh = (lt + d) / 2; la = (lt - d) / 2
            if lh <= 0.1 or la <= 0.1: continue
            h, dr, a = _probs(lh, la); e = (h - ph) ** 2 + (a - pa) ** 2 + (_p_over(lh, la, line) - pov) ** 2
            if best is None or e < best[0]: best = (e, lh, la)
    return round(best[1], 3), round(best[2], 3)

def poisson(l):
    L = math.exp(-l); k = 0; p = random.random()
    while p > L: p *= random.random(); k += 1
    return k

# ---------------- empirijski model minuta (walk-forward) ----------------
_MINI = {}
def _mini(path):
    """{id: (minute, starts, status, chance_next, tip, momcad)} iz jedne snimke (kesirano)"""
    if path not in _MINI:
        d = json.load(open(path))
        _MINI[path] = {e['id']: (e['minutes'], e['starts'], e['status'], e['chance_of_playing_next_round'], e['element_type'], e['team']) for e in d['elements']}
    return _MINI[path]
def _solve(A, B):
    n = len(B); A = [r[:] for r in A]; B = B[:]
    for i in range(n):
        for j in range(i + 1, n):
            f = A[j][i] / A[i][i]
            for k in range(i, n): A[j][k] -= f * A[i][k]
            B[j] -= f * B[i]
    w = [0.0] * n
    for i in reversed(range(n)): w[i] = (B[i] - sum(A[i][k] * w[k] for k in range(i + 1, n))) / A[i][i]
    return w
def _ridge(X, y, lam, prior):
    n = len(prior)
    A = [[sum(x[i] * x[j] for x in X) + (lam if i == j else 0) for j in range(n)] for i in range(n)]
    B = [sum(x[i] * yy for x, yy in zip(X, y)) + lam * prior[i] for i in range(n)]
    return _solve(A, B)
def minutes_model(g, latest=None):
    """Empirijski model minuta za predvidanje kola g. WALK-FORWARD: koristi samo kola h < g, tj. razlike snimki
    snapshot_before(rok h+1) - snapshot_before(rok h); najnovija snimka je ona prije roka kola g.
    Po igracu i kolu biljezi (started, minute). Kola u kojima momcad nema tocno 1 utakmicu (blank/DGW) ili ona nije zavrsena se preskacu.
    Vraca dict: obs (id -> [(h, s, dm)]), cal (a, b1, b2) za P(start) iz sezonske i zadnje-3 stope starta (ridge, kalibracija na kolima < g),
    te zdruzene (po poziciji) empirijske distribucije minuta."""
    latest = latest or load_bootstrap(); EV = deadlines(latest)
    fx = json.load(open(os.path.join(D, 'fixtures.json'))); nfix = {}; done = {}
    for f in fx:
        if f['event']:
            for t in (f['team_h'], f['team_a']):
                nfix[(f['event'], t)] = nfix.get((f['event'], t), 0) + 1
                done[(f['event'], t)] = done.get((f['event'], t), True) and bool(f['finished'] or f.get('finished_provisional'))
    st_ = {}
    for h in range(1, g + 1):
        p = snapshot_before(EV[h]); st_[h] = (p, _mini(p) if p else {})
    cur = st_[g][1]
    obs = {}; res = {}
    for h in range(1, g):
        (p0, s0), (p1, s1) = st_[h], st_[h + 1]
        if not p1 or p0 == p1: continue
        r = {}
        for pid, v in s1.items():
            a = s0.get(pid, (0, 0))
            tm = (cur.get(pid) or v)[5]
            if nfix.get((h, tm), 0) != 1 or not done.get((h, tm), False): continue
            dm, ds = v[0] - a[0], v[1] - a[1]
            if dm < 0 or ds < 0: continue
            r[pid] = (1 if ds >= 1 else 0, dm); obs.setdefault(pid, []).append((h, r[pid][0], dm))
        res[h] = r
    # kalibracija P(start) na kolima h in [2, g-1]: s ~ a + b1*sezonska + b2*zadnja3 (samo zdravi igraci)
    X, Y = [], []
    for h in range(2, g):
        if h not in res: continue
        for pid, v in st_[h][1].items():
            if v[2] != 'a' or v[3] not in (None, 100) or pid not in res[h]: continue
            ps = min(1.0, v[1] / (h - 1))
            last = [res[k][pid][0] for k in range(max(1, h - 3), h) if k in res and pid in res[k]]
            X.append([1, ps, sum(last) / len(last) if last else ps]); Y.append(res[h][pid][0])
    cal = _ridge(X, Y, 100.0, [0.0, 0.5, 0.5]) if X else [0.0, 0.5, 0.5]
    # zdruzene distribucije po poziciji
    pos = {pid: v[4] for pid, v in cur.items()}
    lt, mid, sub = {}, {}, []
    ns = {k: [0, 0, 0, 0] for k in (1, 2, 3, 4)}     # starts, <60, 60+, 90
    for pid, L in obs.items():
        ps_ = pos.get(pid)
        if ps_ is None: continue
        for h, s, dm in L:
            if s:
                ns[ps_][0] += 1
                if dm < 60: ns[ps_][1] += 1; lt.setdefault(ps_, []).append(dm)
                else:
                    ns[ps_][2] += 1
                    if dm >= 90: ns[ps_][3] += 1
                    else: mid.setdefault(ps_, []).append(dm)
            elif dm > 0: sub.append(min(dm, 90))
    q_pos = {k: (v[1] + 1) / (v[0] + 10) for k, v in ns.items()}
    f_pos = {k: (v[3] + 1) / (v[2] + 2) for k, v in ns.items()}
    allbelow = [x for L in lt.values() for x in L]; allmid = [x for L in mid.values() for x in L]
    return dict(g=g, obs=obs, cal=cal, q_pos=q_pos, f_pos=f_pos, ns=ns, sub=sub or [20],
                lt={k: (lt.get(k) if len(lt.get(k, [])) >= 15 else allbelow) or list(range(10, 60)) for k in (1, 2, 3, 4)},
                mid={k: (mid.get(k) if len(mid.get(k, [])) >= 15 else allmid) or list(range(60, 90)) for k in (1, 2, 3, 4)})

# ---------------- simulacija ----------------
class _MV:
    """pogled na minute jedne simulacije: mv[pid] -> minute"""
    __slots__ = ('a', 'ix')
    def __init__(self, a, ix): self.a = a; self.ix = ix
    def __getitem__(self, pid): return self.a[self.ix[pid]]
class SimList(list):
    """lista simulacija (dict id->bodovi); .mins[i][id] = minute; .matches = [(h_id, a_id, lam_h, lam_a)]"""
    mins = None; matches = None

def run(d, games, fixtures, N=3000, HOME=1.11, AWAY=0.89, K=4, KP=450, SCALE=1.0, GKB=False, SUBP=0.3, LAM=None, seed=None,
        MINS=0, ASTFIX=0, GCFIX=0, SIGMA=0.0, ASTR=0.9, MM=None, SIGO=None, POSCAL=0, GKSUB=None, BONK=1.0):
    """fixtures: lista (h_short, a_short, ...). Vraca PL, lam, sims, avg.
    MINS: empirijski model minuta (treba MM = minutes_model(g)); ASTFIX: asistent se ponovno vuce (ne gubi se kad je == strijelac), vjerojatnost ASTR;
    GCFIX: primljeni golovi samo dok je igrac na terenu (minute golova); SIGMA: sd zajednickog lognormalnog sumu na lambdu momcadi po simulaciji (SIGO: isto, ali za momcadi cija je lambda iz kladionica; None = SIGMA).
    POSCAL: xg90/xa90 igraca mnozi se s kalibracijom po poziciji (goals/xG, assists/xA iz kumulativa snimke d); GKSUB: P(ulaska s klupe) za GK (None = SUBP); BONK: faktor (0-1) koji tanji bonus bodove (1 = v0.5)."""
    if seed is not None: random.seed(seed)
    T, TID = teams(d)
    E = d['elements']
    att, dfc = {}, {}
    for t in T:
        pl = [e for e in E if e['team'] == t]
        att[t] = sum(float(e['expected_goals']) for e in pl) / games
        dfc[t] = sum(float(e['expected_goals_conceded']) for e in pl if e['element_type'] == 1) / games
    avg = st.mean(att.values()); w = games / (games + K)
    att = {t: w * v + (1 - w) * avg for t, v in att.items()}
    dfc = {t: w * v + (1 - w) * avg for t, v in dfc.items()}
    cnt = {}
    for h, a, *_ in fixtures: cnt[h] = cnt.get(h, 0) + 1; cnt[a] = cnt.get(a, 0) + 1
    lam, matches, sg = {}, [], {}
    for h, a, *_ in fixtures:
        lh = att[TID[h]] * dfc[TID[a]] / avg * HOME * SCALE; la = att[TID[a]] * dfc[TID[h]] / avg * AWAY * SCALE
        if LAM:
            v = LAM.get((h, a)) or (LAM.get(h) if cnt[h] == 1 and cnt[a] == 1 else None)
            if v: lh, la = v[0], v[1]; sg[TID[h]] = sg[TID[a]] = SIGMA if SIGO is None else SIGO
        matches.append((TID[h], TID[a], lh, la))
        lam.setdefault(TID[h], (lh, la, TID[a])); lam.setdefault(TID[a], (la, lh, TID[h]))
    for t in T: sg.setdefault(t, SIGMA)
    pcal = {pos: (1.0, 1.0) for pos in (1, 2, 3, 4)}
    if POSCAL:
        for pos in (2, 3, 4):
            pl = [e for e in E if e['element_type'] == pos]
            xg = sum(float(e['expected_goals']) for e in pl); xa = sum(float(e['expected_assists']) for e in pl)
            pcal[pos] = ((sum(e['goals_scored'] for e in pl) + 20) / (xg + 20), (sum(e['assists'] for e in pl) + 20) / (xa + 20))
    posmean = {}
    for pos in (1, 2, 3, 4):
        pl = [e for e in E if e['element_type'] == pos and e['minutes'] > 90] or [e for e in E if e['element_type'] == pos]
        posmean[pos] = (st.mean(float(e['expected_goals_per_90']) for e in pl), st.mean(float(e['expected_assists_per_90']) for e in pl))
    if MINS and MM is None: MM = minutes_model(games + 1)      # kolo koje se predvida = games + 1 (snimka d je prije njegovog roka)
    PL = {}; SP = {}
    for e in E:
        if e['team'] not in lam: continue
        m = e['minutes']; starts = e['starts']; pos = e['element_type']
        p_raw = min(1.0, starts / games) if games else 0.5
        cop = e['chance_of_playing_next_round']; out = e['status'] in ('i', 's', 'u', 'n')
        q60 = f90 = None
        if MINS:
            ob = MM['obs'].get(e['id'], []); last = [s for h, s, _ in ob if h >= MM['g'] - 3]
            a0, b1, b2 = MM['cal']; ps = p_raw
            p_start = min(0.97, max(0.0, a0 + b1 * ps + b2 * (sum(last) / len(last) if last else ps)))
            sm = [dm for h, s, dm in ob if s]; n_s = len(sm); k_lt = sum(1 for x in sm if x < 60)
            q60 = (k_lt + 8 * MM['q_pos'][pos]) / (n_s + 8)
            n60 = n_s - k_lt; k90 = sum(1 for x in sm if x >= 90)
            f90 = (k90 + 6 * MM['f_pos'][pos]) / (n60 + 6)
        else: p_start = p_raw
        psub = GKSUB if (pos == 1 and GKSUB is not None) else SUBP
        if out: p_start = 0.0; p_raw = 0.0; psub = 0.0
        elif cop is not None: p_start *= cop / 100; p_raw *= cop / 100
        wp = m / (m + KP)
        PL[e['id']] = dict(p_start=p_start, p_raw=p_raw, p_sub=psub, mps=min(90, m / starts) if starts else 60, pos=pos, team=e['team'],
            xg90=pcal[pos][0] * (wp * float(e['expected_goals_per_90']) + (1 - wp) * posmean[pos][0]),
            xa90=pcal[pos][1] * (wp * float(e['expected_assists_per_90']) + (1 - wp) * posmean[pos][1]),
            dc90=float(e['defensive_contribution_per_90']), saves90=e['saves'] / max(m, 1) * 90,
            yc=e['yellow_cards'] / max(starts, 1), name=e['web_name'], q60=q60, f90=f90)
    pidx = {pid: i for i, pid in enumerate(PL)}; nP = len(PL)
    ACT = {}      # momcad -> lista tuple igraca koji imaju ikakvu sansu igrati
    for pid, p in PL.items():
        if p['p_start'] <= 0 and p['p_sub'] <= 0: continue
        pos = p['pos']
        ACT.setdefault(p['team'], []).append((pid, pos, p['p_start'], p['p_sub'], p['mps'], p['q60'], p['f90'], p['xg90'], p['xa90'], p['dc90'], p['saves90'], p['yc'],
                                              MM['lt'][pos] if MINS else None, MM['mid'][pos] if MINS else None))
    SUBM = MM['sub'] if MINS else None
    GP = {1: 10, 2: 6, 3: 5, 4: 4}
    rnd = random.random; choices = random.choices; exp = math.exp
    sims = SimList(); mins_l = []
    for _ in range(N):
        eps = {t: exp(sg[t] * random.gauss(0, 1) - sg[t] * sg[t] / 2) for t in lam} if any(sg.values()) else None
        pts = dict.fromkeys(PL, 0); mn = bytearray(nP)
        for th, ta, lh, la in matches:
            if eps: lh *= eps[th]; la *= eps[ta]
            gh = poisson(lh); ga = poisson(la)
            gm = {th: [rnd() * 90 for _ in range(gh)], ta: [rnd() * 90 for _ in range(ga)]}      # minute postignutih golova
            for t, g, gc, lopp in ((th, gh, ga, la), (ta, ga, gh, lh)):
                on = []      # (tuple igraca, minute, startao)
                for pl in ACT.get(t, ()):
                    pid, pos, pst, psub, mps, q60, f90, xg, xa, dc, sv, yc, lt, md = pl
                    r = rnd()
                    if r < pst:
                        if MINS:
                            if rnd() < q60: m = lt[int(rnd() * len(lt))]
                            elif rnd() < f90: m = 90
                            else: m = md[int(rnd() * len(md))]
                        else: m = mps
                        on.append((pl, m, True))
                    elif r < pst + psub * (1 - pst):
                        m = SUBM[int(rnd() * len(SUBM))] if MINS else 20
                        on.append((pl, m, False))
                if not on: continue
                sc, asst = {}, {}
                if g:
                    ids = [x[0][0] for x in on]; wg = [x[0][7] * x[1] for x in on]; wa = [x[0][8] * x[1] for x in on]
                    for _g in range(g):
                        s = choices(range(len(ids)), wg)[0]; sc[ids[s]] = sc.get(ids[s], 0) + 1
                        if ASTFIX:
                            if rnd() < ASTR and len(ids) > 1:
                                w2 = wa[:]; w2[s] = 0
                                if sum(w2) > 0:
                                    a = choices(range(len(ids)), w2)[0]; asst[ids[a]] = asst.get(ids[a], 0) + 1
                        elif rnd() < 0.75:
                            a = choices(range(len(ids)), wa)[0]
                            if a != s: asst[ids[a]] = asst.get(ids[a], 0) + 1
                gcm_l = gm[ta if t == th else th]
                for pl, m, started in on:
                    pid, pos, pst, psub, mps, q60, f90, xg, xa, dc, sv, yc, lt, md = pl
                    m = min(m, 90)
                    if GCFIX:
                        if not gc: gcm = 0
                        elif started: gcm = sum(1 for x in gcm_l if x < m)
                        else: gcm = sum(1 for x in gcm_l if x >= 90 - m)
                    else: gcm = gc
                    pt = 2 if m >= 60 else 1
                    gl = sc.get(pid, 0); a = asst.get(pid, 0)
                    pt += gl * GP[pos] + a * 3
                    if pos in (1, 2):
                        if m >= 60 and gcm == 0: pt += 4
                        if GCFIX:
                            pt -= gcm // 2
                        elif gc >= 2: pt -= int(gc * m / 90) // 2
                    if pos == 3 and m >= 60 and gcm == 0: pt += 1
                    if pos == 1: pt += poisson(sv * m / 90 * lopp / avg) // 3
                    dcn = poisson(dc * m / 90)
                    if (pos == 2 and dcn >= 10) or (pos in (3, 4) and dcn >= 12): pt += 2
                    if rnd() < yc: pt -= 1
                    bn = 0
                    if gl >= 2: bn += 3
                    elif gl + a > 0: bn += choices([0, 1, 2, 3], [0.3, 0.2, 0.2, 0.3])[0]
                    elif pos in (1, 2) and gc == 0 and rnd() < 0.15: bn += 1
                    if GKB and pos == 1 and m >= 60: bn += choices([0, 1, 2, 3], [0.75, 0.1, 0.08, 0.07])[0]
                    if bn and BONK < 1.0 and rnd() >= BONK: bn = 0
                    pt += bn
                    pts[pid] += pt; i = pidx[pid]; mn[i] = min(255, mn[i] + max(1, int(m)))
        sims.append(pts); mins_l.append(_MV(mn, pidx))
    sims.mins = mins_l; sims.matches = matches
    return PL, lam, sims, avg

# ---------------- momcad: autosub, kapetan, chipovi ----------------
def team_points(order, pos, cap, vc, s, mv=None, chip=None):
    """Bodovi FPL momcadi u jednoj simulaciji.
    order: 15 id-eva u redoslijedu pickova (11 prvih = postava, zatim klupa 12-15 po prioritetu; klupa[0] je GK rezerva)
    pos: id->tip (1 GK, 2 DEF, 3 MID, 4 FWD); s: id->bodovi; mv: id->minute (None = proxy: odigrao ako bodovi != 0)
    Autosub: samo GK mijenja GK; klupa po redoslijedu; formacija min DEF3/MID2/FWD1. Kapetan x2 (3xc: x3); VC preuzima samo ako kapetan ima 0 minuta.
    chip 'bboost': svih 15 se broji, bez autosubova."""
    mn = (lambda p: mv[p]) if mv is not None else (lambda p: s[p])
    if chip == 'bboost': final = list(order)
    else:
        final = list(order[:11]); bench = order[11:]
        out = [j for j, p in enumerate(final) if mn(p) == 0]
        if out:
            c = {2: 0, 3: 0, 4: 0}
            for p in final:
                if pos[p] != 1: c[pos[p]] += 1
            for q in bench:
                if not out: break
                if mn(q) == 0: continue
                for j in out:
                    p = final[j]
                    if (pos[q] == 1) != (pos[p] == 1): continue
                    if pos[q] != 1:
                        c2 = dict(c); c2[pos[p]] -= 1; c2[pos[q]] += 1
                        if c2[2] < 3 or c2[3] < 2 or c2[4] < 1: continue
                        c = c2
                    final[j] = q; out.remove(j); break
    tot = 0
    for p in final: tot += s[p]
    k = None
    if cap is not None and mn(cap) != 0 and cap in final: k = cap
    elif vc is not None and mn(vc) != 0 and vc in final: k = vc
    if k is not None: tot += (2 if chip == '3xc' else 1) * s[k]
    return tot
