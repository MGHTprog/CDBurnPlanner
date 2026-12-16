import itertools, random, time
import disc_planner as dp

def plan(w, spec, mode='free', seconds=2):
    items = dp.smart_stock(spec,0)
    media = sorted(items,key=lambda m:-m[0])
    order = [items.index(m) for m in media]
    rows,proven = dp.mixed(w,media,'smart',mode,seconds,order)
    if seconds:
        assert proven
    if not rows:
        return []
    indices = [x for i,g in rows for x in g]
    assert (indices if mode=='ordered' else sorted(indices))==list(range(len(w)))
    assert all(sum(w[x] for x in g)<=media[i][1] for i,g in rows)
    return [media[i][1] for i,g in rows]

def baseline(w,mode):
    caps=[12,12,10,5]
    best = None
    for seq in itertools.product(range(4),repeat=len(w)):
        if mode=='ordered' and len(set(seq))!=1+sum(x!=y for x,y in zip(seq,seq[1:])):
            continue
        if any(sum(w[j] for j,k in enumerate(seq) if k==i)>caps[i] for i in set(seq)):
            continue
        score=(len(set(seq)),sum(caps[i] for i in set(seq)))
        if best is None or score<best:
            best=score
    return best

random.seed(4)
for mode in ['ordered','free']:
    for _ in range(75):
        w=[random.randint(0,12) for _ in range(random.randint(1,5))]
        p=plan(w,'12sx2,10sx1,5sx1',mode)
        assert ((len(p),sum(p)) if p else None)==baseline(w,mode),(w,mode,p)
    for sizes,want in [([120,95],[128,100]),([90,90],[100,100]),([120,20],[128,25]),([80],[100]),([0],[25])]:
        got=plan([n*10**9//2048 for n in sizes],'128,100,50,25',mode)
        assert got==[dp.PRESETS['BD'+str(k)][0] for k in want],(sizes,got)
    assert plan([12,4],'12s,10s,5s',mode,0)==[12,5]
assert plan([12,4],'5s,12s')==[5,12]
print('smart OK')
