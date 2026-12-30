"""가운데 물체만 남긴 가벼운 파일 scene-low.sog 를 만든다. PC 와 안드로이드가 먼저 연다.

무엇   scene.sog → scene-low.sog
하는 일 1. 바닥 평면을 찾는다  2. 바닥 위로 올라온 덩어리 중 장면 가운데 것을 고른다
       3. 그 물체는 개수·크기·색을 원본 그대로 둔다  4. 바닥은 물체 둘레만 성기게 깐다
       나머지 배경은 버린다. 물체의 자리나 모양을 사람이 적어 넣지 않는다.
근거   보여 주려는 것은 물체인데 원본 알갱이의 대부분이 배경이었다. 사진에서 배경을 지우면
       카메라 위치를 맞출 단서가 사라지므로, 점이 나온 뒤에 자른다. 옆 물건과 붙어 있어도
       그 사이는 높이가 낮아지므로, 높이의 골짜기를 경계로 나눈다. .sog 는 zip 이고 안의
       webp 는 무손실이라 화소를 골라 다시 담으면 GPU 도 원본 .ply 도 필요 없다.
전제   물체 하나를 바닥에 놓고 그 둘레를 찍은 장면. 방처럼 넓은 공간에는 맞지 않는다.
이력   2026-11-14 코랩에서 scene.ply 로 만드는 방식으로 작성
       2026-12-30 로컬에서 scene.sog 로 바로 만들도록 변경 (scene.ply 는 저장소에 없다)
       2026-12-30 3개 중 1개 뽑기 → 칸마다 하나 + 색 평균, 배경은 더 성기게
       2026-12-30 가운데 물체를 자동으로 골라 원본 그대로 두고, 배경은 잘라 냄

    uv run --no-project --with pillow --with numpy --with scipy python scripts/make_light.py scene.sog scene-low.sog
    (끝에 nofloor 를 붙이면 바닥도 뺀다)
"""
import io
import json
import math
import sys
import zipfile

import numpy as np
from PIL import Image
from scipy import ndimage

# 길이는 모두 "장면 대각선의 몇 배" 다. 장면이 바뀌어도 고치지 않는다.
FLAT = 0.005            # 바닥에서 이만큼 안이면 바닥에 붙은 점
LIFT = 0.020            # 이만큼 솟은 곳에서 덩어리를 찾는다
EDGE = 0.010            # 찾은 덩어리는 이 높이까지 내려가며 남긴다
GRID = 0.005            # 위에서 내려다본 높이 지도의 칸
FLOOR_CELL = 0.0025     # 바닥은 이 칸마다 알갱이 하나
FLOOR_DEEP = 0.020      # 바닥이 조금 휘어도 이만큼 아래까지는 바닥으로 본다
VALLEY = 1.3            # 두 봉우리 중 낮은 쪽이 골짜기의 이 배수보다 높으면 다른 물건
MARGIN = 1.15           # 바닥을 까는 둘레 / 물체의 반지름
FILL = 0.487            # 바닥 알갱이 반지름 / 칸. 이보다 작으면 틈이 보인다


def find_floor(pos, size, middle):
    """가운데 쪽 점이 가장 많이 놓인 평면. (위쪽 방향, 평면 위의 한 점)"""
    rng = np.random.default_rng(0)
    away = np.linalg.norm(pos - middle, axis=1)
    pool = np.flatnonzero(away < np.quantile(away, 0.6))
    q = pos[rng.choice(pool, min(30000, len(pool)), replace=False)]
    best, up, point = 0, None, None
    for _ in range(600):
        a, b, c = q[rng.choice(len(q), 3, replace=False)]
        n = np.cross(b - a, c - a)
        if np.linalg.norm(n) < 1e-12:
            continue
        n /= np.linalg.norm(n)
        near = (np.abs((q - a) @ n) < FLAT * size).sum()
        if near > best:
            best, up, point = near, n, a
    for _ in range(3):      # 고른 평면에 붙은 점만으로 다시 맞춘다
        on = q[np.abs((q - point) @ up) < FLAT * size]
        point = on.mean(0)
        up = np.linalg.svd(on - point, full_matrices=False)[2][2]
    # 물체는 바닥 위에 있으므로 장면 가운데가 놓인 쪽이 위다
    return (up if (middle - point) @ up > 0 else -up), point


def split_by_valley(top):
    """높이 지도를 봉우리별로 나눈다. 골짜기가 얕으면 한 물건으로 합친다."""
    flat, width = top.ravel(), top.shape[1]
    label = np.full(flat.size, -1)
    parent, peak = [], []

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    steps = (-1, 1, -width, width, -width - 1, -width + 1, width - 1, width + 1)
    order = np.argsort(-flat, kind="stable")
    for i in order[flat[order] > 0]:        # 높은 곳부터 물을 빼듯 내려간다
        near = [i + s for s in steps if 0 <= i + s < flat.size and label[i + s] >= 0]
        if not near:
            parent.append(len(parent))
            peak.append(flat[i])
            label[i] = len(parent) - 1
            continue
        label[i] = label[max(near, key=lambda t: flat[t])]
        meet = sorted({root(label[t]) for t in near}, key=lambda r: -peak[r])
        for r in meet[1:]:
            if peak[r] < VALLEY * flat[i]:
                parent[r] = meet[0]
    return np.array([root(k) if k >= 0 else -1 for k in label]).reshape(top.shape)


def pick_object(pos):
    """(물체인 점, 바닥으로 깔 점, 장면 대각선)"""
    size = np.linalg.norm(np.ptp(pos, axis=0))
    middle = np.median(pos, axis=0)
    up, point = find_floor(pos, size, middle)
    side = np.cross(up, np.eye(3)[np.argmin(np.abs(up))])
    side /= np.linalg.norm(side)
    x, y = (pos - middle) @ side, (pos - middle) @ np.cross(up, side)
    height = (pos - point) @ up

    cell = GRID * size
    gx = ((x - x.min()) / cell).astype(int) + 1
    gy = ((y - y.min()) / cell).astype(int) + 1
    shape = (gx.max() + 2, gy.max() + 2)
    key = gx * shape[1] + gy
    high = np.flatnonzero(height > LIFT * size)
    if not len(high):
        raise ValueError("바닥 위로 솟은 물체를 못 찾았습니다.")
    high = high[np.lexsort((height[high], key[high]))]
    start = np.r_[0, np.flatnonzero(np.diff(key[high])) + 1]
    count = np.diff(np.r_[start, len(high)])

    # 칸마다 위쪽 90% 높이. 맨 위 값은 튄 점 하나에 흔들려서 쓰지 않는다
    top, many = np.zeros(shape), np.zeros(shape)
    top.ravel()[key[high][start]] = height[high][start + ((count - 1) * 0.9).astype(int)]
    many.ravel()[key[high][start]] = count
    solid = ndimage.binary_fill_holes(many >= max(3, np.median(count) * 0.25))
    weight = ndimage.gaussian_filter((top > 0) * 1.0, 1.5)
    top = np.where(solid, ndimage.gaussian_filter(top, 1.5) / np.maximum(weight, 1e-6), 0)

    label = split_by_valley(top)
    here = (int(-x.min() / cell) + 1, int(-y.min() / cell) + 1)
    _, (ix, iy) = ndimage.distance_transform_edt(label < 0, return_indices=True)
    # 장면 가운데에서 가장 가까운 덩어리. 컵처럼 속이 낮은 물체는 안쪽도 물체로 채운다
    shape_of = ndimage.binary_fill_holes(label == label[ix[here], iy[here]])
    thing = shape_of[gx, gy] & (height > EDGE * size)

    cx, cy = np.median(x[thing]), np.median(y[thing])
    reach = MARGIN * np.quantile(np.hypot(x[thing] - cx, y[thing] - cy), 0.995)
    floor = (np.hypot(x - cx, y - cy) < reach) & (np.abs(height + (FLOOR_DEEP - EDGE) / 2 * size)
                                                  <= (FLOOR_DEEP + EDGE) / 2 * size)
    return thing, floor, size


def main(src: str, dst: str, with_floor: bool) -> int:
    with zipfile.ZipFile(src) as z:
        meta = json.loads(z.read("meta.json"))
        if meta.get("version") != 2 or "shN" in meta \
                or np.ptp(meta["scales"]["codebook"]) > 1e-6:
            print("각도별 색이 없고 알갱이 크기가 모두 같은 SOG v2 만 다룹니다.")
            return 1
        n = meta["count"]
        px = {}
        for part in ("means", "scales", "quats", "sh0"):
            for name in meta[part]["files"]:
                a = np.asarray(Image.open(io.BytesIO(z.read(name))).convert("RGBA")).reshape(-1, 4)
                if len(a) < n:
                    print(f"{name}: 화소 {len(a):,}개가 알갱이 {n:,}개보다 적습니다.")
                    return 1
                px[name] = a[:n].copy()

    # 자리: 16비트를 두 장에 나눠 담았고, 로그로 눌러 둔 값이다
    lo, hi = (px[f][:, :3].astype(np.float64) for f in meta["means"]["files"])
    mins, maxs = np.array(meta["means"]["mins"]), np.array(meta["means"]["maxs"])
    v = mins + (hi * 256 + lo) / 65535 * (maxs - mins)
    pos = np.sign(v) * np.expm1(np.abs(v))

    thing, floor, size = pick_object(pos)
    keep = np.flatnonzero(thing)
    if with_floor:
        mat = np.flatnonzero(floor & ~thing)
        g = np.floor((pos[mat] - pos.min(0)) / (FLOOR_CELL * size)).astype(np.int64)
        span = g.max(0) + 1
        _, cell, num = np.unique((g[:, 0] * span[1] + g[:, 1]) * span[2] + g[:, 2],
                                 return_inverse=True, return_counts=True)

        def mean(a):
            return np.bincount(cell, a, len(num)) / num

        # 칸의 가운데에 가장 가까운 알갱이를 남기고, 색은 칸 평균을 색 표의 번호로 되돌린다
        mid = np.stack([mean(pos[mat, k]) for k in range(3)], 1)
        order = np.lexsort((((pos[mat] - mid[cell]) ** 2).sum(1), cell))
        first = order[np.r_[0, np.cumsum(num)[:-1]]]
        sh0 = px[meta["sh0"]["files"][0]]
        book = np.array(meta["sh0"]["codebook"])
        rank = np.argsort(book)
        edges = (book[rank][1:] + book[rank][:-1]) / 2
        for k in range(3):
            sh0[mat[first], k] = rank[np.searchsorted(edges, mean(book[sh0[mat, k]]))]
        keep = np.sort(np.r_[keep, mat[first]])     # 원래 순서(공간 순서)라야 잘 압축된다
    m = len(keep)

    # 반지름 표: 0번 물체(원본 그대로), 1번 바닥 (값은 로그)
    base = meta["scales"]["codebook"][0]
    wide = max(base, math.log(FILL * FLOOR_CELL * size))
    meta["scales"]["codebook"] = [base] + [wide] * 255
    px[meta["scales"]["files"][0]][:, :3] = np.where(thing, 0, 1)[:, None]

    w = math.ceil(math.sqrt(m) / 4) * 4
    h = math.ceil(m / w / 4) * 4
    out = {}
    for name, a in px.items():
        b = np.zeros((w * h, 4), np.uint8)
        b[:, 3] = 255
        b[:m] = a[keep]
        buf = io.BytesIO()
        # exact: 투명한 화소의 색도 그대로 둔다. 색이 아니라 데이터라서 바뀌면 안 된다
        Image.fromarray(b.reshape(h, w, 4)).save(
            buf, "WEBP", lossless=True, exact=True, quality=100, method=4)
        back = np.asarray(Image.open(io.BytesIO(buf.getvalue())).convert("RGBA"))
        if not np.array_equal(back.reshape(-1, 4), b):
            print(f"{name}: 다시 읽은 값이 다릅니다.")
            return 1
        out[name] = buf.getvalue()

    meta["count"] = m
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED) as z:
        for name, data in out.items():
            z.writestr(name, data)
        z.writestr("meta.json", json.dumps(meta))
    print(f"{n:,} -> {m:,} · 물체 {thing.sum():,} ({thing.mean() * 100:.1f}%) · 바닥 {m - thing.sum():,}")
    print("화면으로 꼭 확인하십시오. 옆 물건이 딸려 오거나 물체가 잘렸을 수 있습니다.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        print(__doc__)
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2], "nofloor" not in sys.argv[3:]))
