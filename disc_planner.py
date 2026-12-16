"""通用文件光盘分盘计算器 | Python 3.9+ | 只读文件元数据，不拆文件、不刻盘。
python disc_planner.py "D:/DeepSeek" --mode both --count 4
python disc_planner.py . --mode free --capacity 128GB --reserve 100MiB
python disc_planner.py . --stock "BD128x4,BD25x1"
python disc_planner.py . --stock "BD128x5@30,BD50x3@6,BD25x6@3" --goal cost
默认递归统计所有类型的文件，包含零字节文件，不要求模型分片完整。
顺序模式按相对路径自然排序，文件夹可以跨盘，单个文件不拆分。
--weights 仅用于显式筛选权重，--check-shards 用于显式检查模型分片完整性。
盘型预设为常见空白可录盘参考值，支持 --presets 查看，实盘剩余容量可自定义覆盖。
库存是上限，允许剩余。库存容量不写单位时按 GB，单盘 --capacity 纯数字仍按字节。
--goal count 先减少盘数再减少总容量，capacity 先减少总容量，cost 先减少总价。
顺序模式严格按相对路径自然排序，可调整盘型顺序。每种模式分别限时。
"""
from functools import lru_cache
import argparse
import os
import re
import stat
import sys
import time
from decimal import Decimal
from pathlib import Path

SECTOR = 2048
UNITS = {'': 1, 'b': 1, 's': SECTOR, 'mb': 10**6, 'gb': 10**9, 'g': 10**9, 'm': 10**6,
         'mib': 2**20, 'gib': 2**30}
SHARD = re.compile(r'(.+)-(\d+)-of-(\d+)\.safetensors$', re.I)


def size(value):
    m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*([a-z]*)', value.strip().lower())
    if not m or m[2] not in UNITS:
        raise ValueError('容量示例 128GB、119GiB、62500864s，纯数字按字节计算')
    return int(Decimal(m[1]) * UNITS[m[2]])



# 常见空白可录盘的用户数据容量参考值，单位为 2048 B 数据扇区。
# 格式化、备用区、已写入会话及具体盘片差异均可能改变驱动器报告的可用空间。
PRESETS = {
    'CD': (359849, 'CD-R 80min，Mode 1，参考值'),
    'DVD': (2295104, 'DVD，按 DVD+R 单层容量'),
    'DVD±R': (2295104, 'DVD±R 单层统一规划容量'),
    'DVD-RAM': (2236704, 'DVD-RAM 4.7 GB 格式化参考容量'),
    'DVD-R': (2295104, 'DVD-R 单层统一规划容量'),
    'DVD+R': (2295104, 'DVD+R 单层'),
    'DVD-9': (4171712, 'DVD-9，按 DVD-R DL 容量'),
    'DVD-R-DL': (4171712, 'DVD-R DL'),
    'DVD+R-DL': (4173824, 'DVD+R DL'),
    'BD25': (12219392, 'BD-R 单层'),
    'BD50': (24438784, 'BD-R 双层'),
    'BD100': (48878592, 'BD-R XL 三层'),
    'BD128': (62500864, 'BD-R XL 四层'),
}


# ECMA-421 (2024), Annex A, Table A.1. Each cluster contains 32 data sectors.
DM_CLUSTERS = {'BD25':12288, 'BD50':2*12288, 'BD100':3*16384, 'BD128':4*16384}


def capacity(value, dm=False):
    key = value.strip().upper()
    if key in PRESETS:
        spare = DM_CLUSTERS.get(key,0)*32 if dm else 0
        return (PRESETS[key][0]-spare) * SECTOR
    return size(value)


def parse_reserve(value):
    return None if value.strip().lower() in ('auto','自动','') else size(value)


def base_reserve(raw, reserve):
    if reserve is not None:
        return reserve
    # Planning margins, not disc-format requirements. Also handle measured sizes.
    mib = 2**20
    if raw <= 1024*mib:
        return 2*mib
    if raw <= 5*10**9:
        return 4*mib
    if raw <= 9*10**9:
        return 8*mib
    return 64*mib


def planning_weights(files, reserve):
    if reserve is not None:
        return [f[2] for f in files]
    # UDF file entries, directory entries and directory streams. Spread the
    # small name records over sectors. Image size is checked before streaming.
    dirs = set()
    weights = []
    pending = 0
    for name,_,sectors in files:
        path = ''
        extra = 1
        for part in name.split('/')[:-1]:
            path += '/' + part
            if path not in dirs:
                dirs.add(path)
                extra += 2
                pending += 48 + len(part)*2
        pending += 48 + len(name.rsplit('/',1)[-1])*2
        blocks,pending = divmod(pending,SECTOR)
        # UDF 2.50 mirrors the metadata partition.
        weights.append(sectors+2*(extra+blocks))
    return weights


def show_presets(reserve):
    print('盘型预设采用常见空白盘用户数据容量，GB=10^9 B，GiB=2^30 B。')
    print('名称        扇区数        用户数据字节数       GiB       扣除预留后 GiB')
    for name,(sectors,note) in PRESETS.items():
        n = sectors*SECTOR
        usable = max(0,(n-base_reserve(n,reserve))//SECTOR*SECTOR)
        print(f'{name:11} {sectors:10,d} {n:18,d} {n/2**30:9.4f} {usable/2**30:16.4f}  {note}')
    print('CD 按数据盘 Mode 1，不能用音频的 2352 B/扇区计算文件容量。')
    print('预设不是逐盘检测结果。请以刻录软件报告的 Free Sectors 覆盖预设。')
    print('自定义示例 62500864s 或 128001769472B，GB/GiB 也可用。')



def natural(name):
    return [int(x) if x.isdigit() else x for x in re.split(r'([0-9]+)', name.casefold())]


def scan(root, weights=False, check_shards=False, on_file=None):
    files, groups = [], {}
    def fail(error):
        raise error
    for base, dirs, names in os.walk(root, onerror=fail):
        for d in dirs:
            if (Path(base) / d).is_symlink():
                raise ValueError(f'发现目录链接，请改用实际目录或独立副本 {Path(base)/d}')
        for name in names:
            if on_file:
                on_file(len(files)+1,name)
            p = Path(base) / name
            if weights and not name.lower().endswith('.safetensors'):
                continue
            info = p.stat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f'非常规文件 {p}')
            rel = p.relative_to(root).as_posix()
            n = info.st_size
            files.append((rel, n, (n + SECTOR - 1) // SECTOR))
            m = SHARD.fullmatch(name)
            if m and check_shards:
                groups.setdefault((p.parent, m[1], int(m[3])), []).append(int(m[2]))
                if n == 0:
                    raise ValueError(f'空权重文件 {rel}')
    if not files:
        raise ValueError('未找到符合条件的文件')
    for (folder, prefix, count), nums in groups.items():
        if len(nums) != count or sorted(nums) != list(range(1, count + 1)):
            raise ValueError(f'{folder}/{prefix} 分片不完整或编号重复，应为 1～{count}，实际 {sorted(nums)}')
    return sorted(files, key=lambda f: natural(f[0]))


def ordered(w, cap):
    # 固定顺序时，每次取最长可放前缀即可得到最少盘数。
    def pack(limit):
        bins, used = [[]], 0
        for i, x in enumerate(w):
            if used + x > limit:
                bins.append([])
                used = 0
            bins[-1].append(i)
            used += x
        return bins
    k = len(pack(cap))
    lo, hi = max(w), cap
    while lo < hi:
        mid = (lo + hi) // 2
        if len(pack(mid)) <= k:
            hi = mid
        else:
            lo = mid + 1
    return pack(lo)


def free(w, cap, seconds, initial):
    # 先找可行解，再从容量下界逐个验证更少盘数。
    order = sorted((i for i in range(len(w)) if w[i]), key=lambda i: -w[i])
    if not order:
        return initial, 1
    bins, room = [], []
    for i in order:
        j = min((j for j, r in enumerate(room) if r >= w[i]), key=room.__getitem__, default=None)
        if j is None:
            j = len(room)
            room.append(cap)
            bins.append([])
        bins[j].append(i)
        room[j] -= w[i]
    zeros = [i for i, x in enumerate(w) if not x]
    bins[0].extend(zeros)
    best = initial if len(initial) <= len(bins) else bins
    low = (sum(w) + cap - 1) // cap
    deadline = time.monotonic() + seconds
    while low < len(best):
        try:
            found = exact_free(w, [cap]*low, deadline)
        except (TimeoutError, RecursionError):
            break
        if found:
            return found, low
        low += 1
    return best, low


def exact_free(w,caps,deadline):
    order = sorted((i for i in range(len(w)) if w[i]), key=lambda i: -w[i])
    zeros = [i for i,x in enumerate(w) if not x]
    values = [w[i] for i in order]
    def feasible(k):
        room = list(caps)
        groups = [[] for _ in room]
        failed = set()
        # 对每个阈值，剩余大文件的数量不能超过各盘能提供的槽位总和。
        bounds = [(v, j+1) for j, v in enumerate(values)
                  if j+1 == len(values) or values[j+1] != v]
        def dfs(pos):
            if pos == len(order):
                return True
            if time.monotonic() >= deadline:
                raise TimeoutError
            key = (pos, tuple(sorted(room)))
            if key in failed:
                return False
            for v, end in bounds:
                if end > pos and sum(r // v for r in room) < end - pos:
                    return False
                # 如果槽位必须全部用满，扣除每个槽位的最低占用，再检查小文件。
                if end > pos and end < len(values) and sum(r // v for r in room) == end - pos:
                    slack = [r % v for r in room]
                    for small, last in bounds:
                        if last > end and sum(r // small for r in slack) < last - end:
                            return False
            x = values[pos]
            seen = set()
            for j in sorted(range(k), key=room.__getitem__):
                if room[j] < x or room[j] in seen:
                    continue
                seen.add(room[j])
                room[j] -= x
                groups[j].append(order[pos])
                if dfs(pos+1):
                    return True
                groups[j].pop()
                room[j] += x
            if len(failed) < 80000:
                failed.add(key)
            return False
        if dfs(0):
            groups[0].extend(zeros)
            return groups
    return feasible(len(caps))


def inventory(spec, reserve, goal, dm=False):
    # 每项含标称字节、扣除预留后的扇区数、库存、单价、显示名称。
    media = []
    for part in re.split(r'[,，]', spec):
        m = re.fullmatch(r'(.+?)[xX×*](\d+)(?:@([0-9]+(?:\.[0-9]{1,4})?))?', ''.join(part.split()))
        if not m:
            raise ValueError('库存示例 BD128x4,BD25x1 或 DVD+Rx2@2，自定义 62500864sx4')
        label, count, price = m.groups()
        if label.isdigit():
            label = 'BD'+label if dm and 'BD'+label in DM_CLUSTERS else label+'GB'
        raw = capacity(label,dm)
        usable = (raw-base_reserve(raw,reserve))//SECTOR
        if usable <= 0 or int(count) < 1:
            raise ValueError('每种盘的容量必须大于预留，数量至少为 1')
        if goal == 'cost' and price is None:
            raise ValueError('按价格优化时每种盘都要提供 @单价')
        media.append((raw, usable, int(count), Decimal(price) if price else None, label))
    return sorted(media, key=lambda m: -m[1])


def fit_order(w, caps, deadline):
    # 对每种已用盘的多重集合，只保留能够装下的最长前缀。盘型顺序可调。
    import bisect
    from itertools import accumulate
    prefix = [0, *accumulate(w)]
    @lru_cache(maxsize=80000)
    def solve(left):
        if time.monotonic() > deadline:
            raise TimeoutError
        best = (0, ())
        for j, c in enumerate(left):
            if j and left[j-1] == c:
                continue
            i, steps = solve(left[:j]+left[j+1:])
            end = bisect.bisect_right(prefix, prefix[i]+c)-1
            if end > i and end > best[0]:
                best = end, steps + ((c, i, end),)
            if i == len(w):
                return i, steps
            if best[0] == len(w):
                break
        return best
    try:
        end, steps = solve(tuple(caps))
        if end == len(w):
            ids = list(range(len(caps)))
            plan = []
            for c, start, end in steps:
                j = next(j for j in ids if caps[j] == c)
                ids.remove(j)
                plan.append((j, list(range(start, end))))
            return plan
    finally:
        solve.cache_clear()


def greedy(w, caps, order):
    room = list(caps)
    groups = [[] for _ in room]
    for i in order:
        j = min((j for j,r in enumerate(room) if r >= w[i]), key=room.__getitem__, default=None)
        if j is None:
            return None
        room[j] -= w[i]
        groups[j].append(i)
    return [(j,g) for j,g in enumerate(groups) if g]


def smart_stock(text, reserve, dm=False):
    """Bare Blu-ray sizes use the same sector presets as single-disc mode."""
    items = []
    seen = set()
    for part in re.split(r'[,，、>→]',text):
        match = re.fullmatch(r'([^xX×*]+)(?:[xX×*](\d+))?', ''.join(part.split()))
        if not match:
            raise ValueError('请输入盘型顺序，例如 128,100,50,25 或 128x2,100x1')
        name, count = match.groups()
        name = name.upper()
        if 'BD'+name in PRESETS:
            name = 'BD'+name
        elif name.isdigit():
            name += 'GB'
        raw = capacity(name,dm)
        if raw in seen:
            raise ValueError('请合并重复的盘型：'+name)
        seen.add(raw)
        usable = (raw-base_reserve(raw,reserve))//SECTOR
        if usable < 1 or count and int(count)<1:
            raise ValueError('各盘容量须大于预留，库存至少为 1')
        items.append((raw,usable,int(count) if count else sys.maxsize,None,name))
    return items


def mixed(w, media, goal, mode, seconds, preference=None):
    # 按目标值从小到大枚举库存子集，允许有余盘。只按非降序追加盘型，避免重复。
    from heapq import heappush, heappop
    total = sum(w)
    largest = max(w)
    order = sorted(range(len(w)), key=lambda i: -w[i])
    deadline = time.monotonic()+seconds
    prices = all(m[3] is not None for m in media)
    def priority(ids):
        count = len(ids)
        capacity = sum(media[i][0] for i in ids)
        price = sum(media[i][3] for i in ids) if prices else 0
        if preference is not None:
            return count,capacity,tuple(sorted(preference[i] for i in ids))
        return {'count':(count,capacity,price), 'capacity':(capacity,count,price),
                'cost':(price,count,capacity)}[goal]
    def convert(ids, plan):
        result = [(ids[j], g) for j,g in plan]
        if preference is not None and mode == 'free':
            result.sort(key=lambda item: preference[item[0]])
        return result
    if largest > media[0][1] or total > sum(m[1]*m[2] for m in media):
        return None, True
    # 为超时准备一个已验证可行的候选。
    fallback = None
    ids = []
    for i,m in enumerate(media):
        ids.extend([i]*min(m[2],len(w)-len(ids)))
    caps = [media[i][1] for i in ids]
    if mode == 'free' and preference is not None:
        # Open the next disc only when needed, even with unlimited inventory.
        room, groups = [], []
        for x in order:
            j = min((k for k,r in enumerate(room) if r>=w[x]),key=room.__getitem__,default=None)
            if j is None:
                j = len(room)
                if j == len(caps) or caps[j]<w[x]:
                    break
                room.append(caps[j])
                groups.append([])
            groups[j].append(x)
            room[j] -= w[x]
        else:
            fallback = convert(ids,enumerate(groups))
    elif mode == 'free':
        guess = greedy(w,caps,order)
        if guess:
            fallback = convert(ids,guess)
    else:
        start, guess = 0, []
        for j,c in enumerate(caps):
            end = start
            while end < len(w) and c >= w[end]:
                c -= w[end]
                end += 1
            if end > start:
                guess.append((j,list(range(start,end))))
            start = end
            if start == len(w):
                fallback = convert(ids,guess)
                break
    if fallback and preference is not None:
        # Even when the search times out, downsize each disc within stock limits.
        remaining = [m[2] for m in media]
        sizes = [sum(w[x] for x in group) for _,group in fallback]
        for j in sorted(range(len(sizes)), key=sizes.__getitem__, reverse=True):
            i = next(i for i in reversed(range(len(media))) if remaining[i] and media[i][1]>=sizes[j])
            remaining[i] -= 1
            fallback[j] = (i,fallback[j][1])
        if mode == 'free':
            fallback.sort(key=lambda item: preference[item[0]])
    queue = [(priority(()), (), 0)]
    unknown = False
    try:
        while queue:
            if time.monotonic() > deadline or len(queue)>100000:
                raise TimeoutError
            _, ids, space = heappop(queue)
            if ids and media[ids[0]][1] < largest:
                continue
            first = ids[-1] if ids else 0
            if ids and space >= total:
                caps = [media[i][1] for i in ids]
                if mode == 'ordered':
                    plan = None
                    if preference is not None:
                        candidate, start = [], 0
                        for j in sorted(range(len(ids)),key=lambda j: preference[ids[j]]):
                            end, room = start, caps[j]
                            while end<len(w) and w[end]<=room:
                                room -= w[end]
                                end += 1
                            if end>start:
                                candidate.append((j,list(range(start,end))))
                            start = end
                        if start == len(w):
                            plan = candidate
                    if not plan:
                        plan = fit_order(w,caps,deadline)
                else:
                    plan = greedy(w,caps,order)
                    if not plan:
                        try:
                            groups = exact_free(w,caps,min(deadline,time.monotonic()+max(.25,seconds/4)))
                            plan = [(j,g) for j,g in enumerate(groups) if g] if groups else None
                        except (TimeoutError,RecursionError):
                            unknown = True
                if plan:
                    return convert(ids,plan), not unknown
            if len(ids) >= len(w):
                continue
            available = space + sum(m[1]*m[2] for m in media[first:]) - ids.count(first)*media[first][1]
            if available < total:
                continue
            for i in range(first,len(media)):
                if ids.count(i) < media[i][2]:
                    new = ids+(i,)
                    heappush(queue,(priority(new),new,space+media[i][1]))
    except (TimeoutError,RecursionError):
        unknown = True
    return fallback, not unknown


def report_mixed(a,files,w):
    media = inventory(a.stock,parse_reserve(a.reserve),a.goal)
    print('库存上限',a.stock,' 每盘预留',a.reserve)
    for raw,usable,count,price,label in media:
        print(f'{label} × {count} | 用户数据容量 {raw:,} B ({raw/2**30:.4f} GiB) | 每盘可规划 {usable*SECTOR:,} B ({usable*SECTOR/2**30:.4f} GiB)')
    print('优化顺序', {'count':'盘数 → 总容量 → 价格','capacity':'总容量 → 盘数 → 价格',
                        'cost':'总价 → 盘数 → 总容量'}[a.goal])
    for mode,title in [('ordered','严格连续，自动调整盘型顺序'),('free','允许乱序')]:
        if a.mode not in ('both',mode):
            continue
        plan, proven = mixed(w,media,a.goal,mode,a.seconds)
        print(f'\n[{title}]')
        if not plan:
            print('现有库存放不下' if proven else '搜索未完成，暂未找到可行方案，不能断定放不下')
            continue
        flat = [i for _,g in plan for i in g]
        assert (flat if mode=='ordered' else sorted(flat)) == list(range(len(w)))
        ids = [i for i,_ in plan]
        assert all(ids.count(i)<=m[2] for i,m in enumerate(media))
        print('已确认最优' if proven else '可行方案，搜索未完成，未证明最优', f'共 {len(ids)} 张',
              ' + '.join(f'{m[4]} × {ids.count(i)}' for i,m in enumerate(media) if i in ids))
        print(f'用户数据容量合计 {sum(media[i][0] for i in ids)/1e9:.4f} GB',
              f'扣除预留后剩余 {(sum(media[i][1] for i in ids)-sum(w))*SECTOR/1e9:.4f} GB')
        if all(media[i][3] is not None for i in ids):
            print('总价',sum(media[i][3] for i in ids))
        for j,(i,g) in enumerate(plan,1):
            used = sum(w[x] for x in g)
            assert g and used <= media[i][1]
            print(f'盘 {j:02} | {media[i][4]} | {len(g)} 个文件 | 占用 {used*SECTOR/1e9:.4f} GB | 余 {(media[i][1]-used)*SECTOR:,} 字节')
            for x in sorted(g):
                name,n,_ = files[x]
                print('  ',name,f'  {n:,} B' if a.list else '')


def main():
    p = argparse.ArgumentParser(description='通用文件分盘工具，默认递归统计所有类型文件，支持混合盘型和库存优化。')
    p.add_argument('folder', nargs='?', help='源目录，省略则交互输入')
    p.add_argument('--mode', choices=['ordered','free','both'], default='both', help='连续 / 乱序 / 两者')
    p.add_argument('--capacity', default='BD128', help='盘型或容量，默认 BD128，支持字节及扇区数加 s')
    p.add_argument('--reserve', default='auto', help='默认 auto 按容量和文件数估算，或指定固定值如 4MiB')
    p.add_argument('--count', type=int, default=4, help='手头有几张盘，默认 4')
    p.add_argument('--check-shards', action='store_true', help='可选，检查模型分片是否完整，默认关闭')
    p.add_argument('--weights', action='store_true', help='只统计 .safetensors')
    p.add_argument('--seconds', type=int, default=15, help='每个模式搜索秒数，默认 15')
    p.add_argument('--list', action='store_true', help='另列每个文件及字节数')
    p.add_argument('--stock', help='混合库存上限，如 BD128x4,BD25x1，替代 --capacity 和 --count')
    p.add_argument('--goal', choices=['count','capacity','cost'],default='count', help='库存优化目标：盘数、总容量或价格，价格示例 128GBx4@30,25GBx1@3')
    p.add_argument('--presets', action='store_true', help='显示预设容量表后退出')
    a = p.parse_args()
    if a.presets:
        show_presets(parse_reserve(a.reserve))
        return
    if not a.folder:
        show_presets(parse_reserve(a.reserve))
        a.folder = input('源文件夹路径 > ').strip().strip('"')
        a.mode = {'':'both','1':'ordered','2':'free','3':'both'}.get(input('1 连续  2 乱序  3 都计算 [3] > ').strip())
        a.stock = input('混合库存，如 BD128x4,BD25x1 或 CDx2,DVD+Rx3,DVD-9x1（直接回车使用单盘型） > ').strip() or a.stock
        if a.stock:
            a.goal = {'':'count','1':'count','2':'capacity','3':'cost'}[input('1 最少盘数  2 最小总容量  3 最低价格 [1] > ').strip()]
        else:
            a.capacity = input('盘型 CD/DVD/DVD-9/BD25/BD50/BD100/BD128 或自定义容量 [BD128] > ').strip() or a.capacity
        a.reserve = input(f'每盘预留 [{a.reserve}] > ').strip() or a.reserve
        if not a.stock:
            a.count = int(input('已有盘数 [4] > ').strip() or '4')
        print('统计目录内所有类型的文件，包含子目录。')
    if a.stock is not None and not a.stock.strip():
        raise ValueError('请填写库存')
    if not a.folder or not a.mode or a.count < 1 or a.seconds < 0:
        raise ValueError('请检查目录、模式、盘数和时间')
    raw = capacity(a.capacity)
    reserve = parse_reserve(a.reserve)
    cap = (raw - base_reserve(raw,reserve)) // SECTOR
    if not a.stock and a.goal != 'count':
        raise ValueError('--goal 需要配合 --stock')
    if not a.stock and cap <= 0:
        raise ValueError('单盘容量必须大于预留空间')
    root = Path(a.folder).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError('请输入文件夹路径')
    files = scan(root, a.weights, a.check_shards)
    w = planning_weights(files,reserve)
    if reserve is None:
        print('自动预留按盘型扣除基础空间，文件占用另含目录和文件条目估算。')
    print(f'共 {len(files)} 个文件，合计 {sum(f[1] for f in files):,} 字节。')
    print('按 2048 字节扇区对齐。预留用于文件系统等开销，最终以刻录软件的映像大小为准。')
    if a.stock:
        return report_mixed(a,files,w)
    print(f'用户数据容量 {capacity(a.capacity):,} B，每盘扣除预留后 {cap*SECTOR:,} B ({cap*SECTOR/2**30:.4f} GiB)。')
    if max(w) > cap:
        raise ValueError('单文件超过可用容量，增加盘数也无法放下：' + files[w.index(max(w))][0])
    seq = ordered(w, cap)
    for mode in ('ordered','free'):
        if a.mode not in (mode,'both'):
            continue
        if mode == 'ordered':
            title, plan, low = '按路径自然顺序连续分盘', seq, len(seq)
        else:
            title = '允许打乱顺序'
            plan, low = free(w, cap, a.seconds, seq)
        assert sorted(i for g in plan for i in g) == list(range(len(w)))
        result = '能放下' if len(plan) <= a.count else ('放不下' if low > a.count else '尚未确定')
        label = f'最少 {low} 张' if low == len(plan) else f'搜索未完成，至少 {low} 张，已找到 {len(plan)} 张方案'
        print(f'\n[{title}] {label}，{a.count} 张{result}')
        for j, group in enumerate(plan, 1):
            used = sum(w[i] for i in group)
            assert used <= cap
            print(f'盘 {j:02} | {len(group)} 个文件 | 占用 {used*SECTOR/1e9:.4f} GB | 余 {(cap-used)*SECTOR:,} 字节')
            for i in sorted(group):
                name, n, _ = files[i]
                print('  ', name, f'  {n:,} B' if a.list else '')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, EOFError, KeyError) as e:
        print('错误：', e, file=sys.stderr)
        sys.exit(1)
    finally:
        if len(sys.argv) == 1 and sys.stdin.isatty():
            try:
                input('按回车退出')
            except EOFError:
                pass


