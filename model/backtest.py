"""Backtest / provjera modela na odigranim kolima (v0.5).
Poziv: python3 -I model/backtest.py [--gws 3-11 | 3,4,5] [--n 3000] [--par '{"SIGMA":0.2}'] [--odds] [--out f.json]
Za svako kolo g uzima snimku bootstrapa prije roka kola g (WALK-FORWARD: i model minuta koristi samo kola < g) i stvarne bodove iz razlike snimki.
Kolo se preskace ako nisu sve utakmice zavrsene u data/fixtures.json (osim s --force).
Metrike: igraci (starteri / svi: bias, MAE, Pearson r, log-lik, pokrivenost P10-P90, bias po pozicijama), momcadi (fiksna XI najvise posjedovanih igraca,
ansambl slucajnih XI, stvarne momcadi JA/STIPE/SRBI kad postoje picks u data/entries) i utakmice (lambda).
"""
import json, sys, os, math, random, statistics as st, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core as M
ap = argparse.ArgumentParser(); ap.add_argument('--gws'); ap.add_argument('--n', type=int, default=3000); ap.add_argument('--par', default='{}'); ap.add_argument('--odds', action='store_true'); ap.add_argument('--out')
ap.add_argument('--force', action='store_true'); ap.add_argument('--nxi', type=int, default=150, help='broj slucajnih XI po kolu (ansambl)')
A = ap.parse_args()
latest = M.load_bootstrap(); EV = M.deadlines(latest); T, TID = M.teams(latest)
fin = [e['id'] for e in latest['events'] if e['finished']]
def _gws(t):
    o = []
    for x in t.split(','):
        if '-' in x: a, b_ = x.split('-'); o += range(int(a), int(b_) + 1)
        else: o.append(int(x))
    return o
GWS = _gws(A.gws) if A.gws else [g for g in fin if g >= 3]
PAR = dict(M.PAR_DEFAULT, **json.loads(A.par)); PAR['N'] = A.n
fxall = json.load(open(os.path.join(M.D, 'fixtures.json')))
ENT = {}
for k in ('JA', 'STIPE', 'SRBI'):
    f = os.path.join(M.D, 'entries', f'{k}.json')
    if os.path.exists(f): ENT[k] = json.load(open(f))
rows, trows, xrows, erows, arows = [], [], [], [], []
def pit(sorted_v, x):
    n = len(sorted_v); lo = sum(1 for v in sorted_v if v < x); hi = sum(1 for v in sorted_v if v <= x); return (lo + hi) / 2 / n
for g in GWS:
    gf = [f for f in fxall if f['event'] == g]
    if not gf or not all(f['finished'] for f in gf):
        if not A.force: print(f'GW{g}: preskocen (nisu sve utakmice zavrsene u fixtures.json; --force za ukljuciti)', file=sys.stderr); continue
    s0 = M.snapshot_before(EV[g]); s1 = M.snapshot_before(EV[g + 1]) if g + 1 in EV else None
    if not s0 or not s1: print(f'GW{g}: nema snimke', file=sys.stderr); continue
    d0 = json.load(open(s0)); d1 = json.load(open(s1))
    fx = [f for f in M.fixtures(g, latest) if f[2] is not None]
    LAM = None
    if A.odds:
        cands = sorted(p for p in os.listdir(os.path.join(M.D, 'odds')) if p[0].isdigit() and p[:13] < EV[g].strftime('%Y%m%d-%H%M'))
        if cands: LAM = M.lam_from_odds(g, latest, os.path.join(M.D, 'odds', cands[-1]))
    MM = M.minutes_model(g, latest) if PAR.get('MINS') else None
    PL, lam, sims, avg = M.run(d0, g - 1, fx, LAM=LAM, seed=g, MM=MM, **PAR)
    tp0 = {e['id']: (e['total_points'], e['minutes']) for e in d0['elements']}; tp1 = {e['id']: (e['total_points'], e['minutes']) for e in d1['elements']}
    for h, a, hs, as_, *_ in fx: trows.append((g, h, a, lam[TID[h]][0], lam[TID[a]][0], hs, as_))
    N = len(sims); act = {}; actm = {}
    for pid, p in PL.items():
        if pid not in tp1 or pid not in tp0: continue
        v = sorted(s[pid] for s in sims); cn = {}
        for x in v: cn[x] = cn.get(x, 0) + 1
        a_ = tp1[pid][0] - tp0[pid][0]; act[pid] = a_; actm[pid] = tp1[pid][1] - tp0[pid][1]
        ll = -math.log((cn.get(a_, 0) + 0.5) / (N + 0.5 * 40))      # log-lik s izgladjivanjem (add-0.5, nosac 40 vrijednosti)
        rows.append(dict(gw=g, id=pid, name=p['name'], pos=p['pos'], team=T[p['team']], ep=sum(v) / N, p10=v[N // 10], p90=v[9 * N // 10], ll=ll,
                         act=a_, played=actm[pid] > 0, p_start=p.get('p_raw', p['p_start'])))
    # --- momcadi ---
    own = {e['id']: float(e['selected_by_percent']) for e in d0['elements']}
    byid = {e['id']: e for e in d0['elements']}
    posd = {pid: p['pos'] for pid, p in PL.items()}
    ok = [p for p in PL if p in act and byid[p]['status'] == 'a']
    def top(pos, k): return sorted([p for p in ok if posd[p] == pos], key=lambda p: -own[p])[:k]
    xi = top(1, 1) + top(2, 4) + top(3, 4) + top(4, 2)
    tot = sorted(sum(s[p] for p in xi) for s in sims); sm = sum(tot) / N; sd = (sum((x - sm) ** 2 for x in tot) / N) ** .5
    a_t = sum(act[p] for p in xi)
    xrows.append(dict(gw=g, sim=sm, sd=sd, act=a_t, pit=pit(tot, a_t), cov=int(tot[N // 10] <= a_t <= tot[9 * N // 10]), z=(a_t - sm) / sd))
    rng = random.Random(1000 + g); cand = {k: [p for p in ok if posd[p] == k and PL[p].get('p_raw', PL[p]['p_start']) >= 0.8 and own[p] >= 3] for k in (1, 2, 3, 4)}
    for _ in range(A.nxi):
        nd = rng.choice((3, 4, 5)); nm = rng.choice([x for x in (2, 3, 4, 5) if 10 - nd - x in (1, 2, 3)]); nf = 10 - nd - nm
        try: x_ = rng.sample(cand[1], 1) + rng.sample(cand[2], nd) + rng.sample(cand[3], nm) + rng.sample(cand[4], nf)
        except ValueError: continue
        tot = sorted(sum(s[p] for p in x_) for s in sims); sm = sum(tot) / N; sd = (sum((v - sm) ** 2 for v in tot) / N) ** .5
        a_t = sum(act[p] for p in x_); erows.append(dict(gw=g, sim=sm, sd=sd, act=a_t, z=(a_t - sm) / sd, cov=int(tot[N // 10] <= a_t <= tot[9 * N // 10])))
    for k, e in ENT.items():
        pk = e.get('picks', {}).get(str(g))
        if not pk: continue
        order = [p['element'] for p in sorted(pk['picks'], key=lambda p: p['position'])]
        if any(p not in PL or p not in act for p in order): continue
        cap = next(p['element'] for p in pk['picks'] if p['is_captain']); vc = next(p['element'] for p in pk['picks'] if p['is_vice_captain']); chip = pk.get('active_chip')
        tot = sorted(M.team_points(order, posd, cap, vc, s, sims.mins[i] if getattr(sims, 'mins', None) else None, chip) for i, s in enumerate(sims))
        class AM(dict): pass
        am = {p: actm[p] for p in order}
        a_t = M.team_points(order, posd, cap, vc, act, am, chip); sm = sum(tot) / N; sd = (sum((v - sm) ** 2 for v in tot) / N) ** .5
        arows.append(dict(gw=g, team=k, chip=chip, sim=sm, sd=sd, act=a_t, official=pk['entry_history']['points'], pit=pit(tot, a_t), cov=int(tot[N // 10] <= a_t <= tot[9 * N // 10]), z=(a_t - sm) / sd))
    print(f'GW{g}: {len(fx)} utakmica, {len(PL)} igraca, lambda {"kladionica" if LAM else "xG"}', file=sys.stderr)
# ---- metrike ----
err = []; ll = ll0 = bs = bs0 = 0; n = 0; avgg = st.mean([r[5] + r[6] for r in trows]) / 2
for g, h, a, lh, la, hs, as_ in trows:
    for l, act_ in ((lh, hs), (la, as_)):
        err.append(l - act_); n += 1
        ll += -l + act_ * math.log(l) - math.lgamma(act_ + 1); ll0 += -avgg + act_ * math.log(avgg) - math.lgamma(act_ + 1)
        bs += (math.exp(-l) - (act_ == 0)) ** 2; bs0 += (math.exp(-avgg) - (act_ == 0)) ** 2
print(f"PAR {json.dumps(PAR)}  GWS {GWS}")
print(f"MOMCADI n={n}: bias lambda {st.mean(err):+.2f}  RMSE {math.sqrt(st.mean(e*e for e in err)):.2f}  LL/utak {ll/n:.4f} (naivni {ll0/n:.4f})  Brier CS {bs/n:.3f} (naivni {bs0/n:.3f})")
def pear(rs):
    xs = [r['ep'] for r in rs]; ys = [r['act'] for r in rs]; mx, my = st.mean(xs), st.mean(ys)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
def stats(rs, lab):
    if not rs: return
    e = [r['ep'] - r['act'] for r in rs]; cov = st.mean(1 if r['p10'] <= r['act'] <= r['p90'] else 0 for r in rs)
    print(f"{lab:22s} n={len(rs):5d} EP={st.mean(r['ep'] for r in rs):4.2f} stv={st.mean(r['act'] for r in rs):4.2f} bias={st.mean(e):+.3f} MAE={st.mean(abs(x) for x in e):.3f} r={pear(rs):.3f} LL={-st.mean(r['ll'] for r in rs):.4f} pokr.P10-P90={cov:.1%}")
S = [r for r in rows if r['p_start'] >= 0.8]
stats(rows, 'SVI igraci'); stats(S, 'STARTERI (p_raw>=.8)')
for pos, l in ((1, 'GK'), (2, 'DEF'), (3, 'MID'), (4, 'FWD')): stats([r for r in S if r['pos'] == pos], '  starteri ' + l)
for pos, l in ((1, 'GK'), (2, 'DEF'), (3, 'MID'), (4, 'FWD')): stats([r for r in rows if r['pos'] == pos], '  svi ' + l)
for g in GWS:
    if any(r['gw'] == g for r in S): stats([r for r in S if r['gw'] == g], f'  starteri GW{g}')
Ss = sorted(S, key=lambda r: r['ep']); k = max(1, len(Ss) // 5)
print("kvintili EP (starteri) -> stvarno:", ', '.join(f"{st.mean(r['ep'] for r in Ss[i*k:(i+1)*k]):.2f}->{st.mean(r['act'] for r in Ss[i*k:(i+1)*k]):.2f}" for i in range(5)))
def teamstat(rs, lab):
    if not rs: return
    print(f"{lab:34s} n={len(rs):4d} sim_sd={st.mean(r['sd'] for r in rs):5.1f}  RMS(akt-sim)={math.sqrt(st.mean((r['act']-r['sim'])**2 for r in rs)):5.1f}  bias(sim-akt)={st.mean(r['sim']-r['act'] for r in rs):+5.1f}  z-RMS={math.sqrt(st.mean(r['z']**2 for r in rs)):.2f}  pokr.P10-P90={st.mean(r['cov'] for r in rs):.0%}")
print("--- TIM-LEVEL (zbroj bodova, bez kapetana/autosuba za XI; cilj z-RMS = 1, pokrivenost 80%) ---")
teamstat(xrows, 'fiksna XI najposjedovanijih (1-4-4-2)'); teamstat(erows, 'ansambl slucajnih XI')
if xrows: print("  PIT fiksne XI po kolu:", ', '.join(f"GW{r['gw']}:{r['pit']:.2f}" for r in xrows))
teamstat(arows, 'stvarne momcadi (picks, autosub, chip)')
for r in arows: print(f"  {r['team']:5s} GW{r['gw']} chip={r['chip']}: sim {r['sim']:.1f} sd {r['sd']:.1f} [P10-P90 pokriveno={bool(r['cov'])}] stvarno(model-pravila) {r['act']} sluzbeno {r['official']} PIT {r['pit']:.2f}")
for k_ in ('JA', 'STIPE', 'SRBI'):
    teamstat([r for r in arows if r['team'] == k_], f'  {k_}')
if A.out: json.dump(dict(players=rows, teams=trows, xi=xrows, ens=erows, act=arows, par=PAR), open(A.out, 'w'))
