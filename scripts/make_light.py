"""알갱이를 약 1/4 로 줄인 가벼운 파일 scene-low.sog 를 만든다. PC 와 안드로이드가 먼저 연다.

무엇   scene.sog → scene-low.sog
하는 일 공간을 작은 정육면체로 나눠 칸마다 알갱이 하나만 남기고, 색은 그 칸의 평균을 쓴다.
       시계 주변은 칸을 작게, 배경은 멀수록 크게 잡는다. 칸이 크면 알갱이도 그만큼 키운다.
근거   .sog 는 zip 이고 안의 webp 는 무손실이다. 화소 하나가 알갱이 하나라서, 화소를
       골라 다시 담으면 GPU 도 원본 .ply 도 필요 없다. 사진 24장의 점이 겹쳐 있어 하나만
       뽑고 나머지 색을 버리면 얼룩져 보인다. 알갱이의 64% 가 시계가 아닌 배경이었다.
이력   2026-11-14 코랩에서 scene.ply 로 만드는 방식으로 작성
       2026-12-30 로컬에서 scene.sog 로 바로 만들도록 변경 (scene.ply 는 저장소에 없다)
       2026-12-30 3개 중 1개 뽑기 → 칸마다 하나 + 색 평균, 배경은 더 성기게
                  (안드로이드에서 지저분해 보이고, PC 에서 느려서)

    uv run --no-project --with pillow --with numpy python scripts/make_light.py scene.sog scene-low.sog
"""
import io
import json
import math
import sys
import zipfile

import numpy as np
from PIL import Image

# 장면을 바꾸면 이 두 값을 다시 정한다. 단위는 장면 좌표다.
CENTER = (0.33, 0.03, -2.0)     # 시계의 가운데 (위에서 본 그림을 그려 눈으로 찾음)
ZONES = (                       # (가운데에서의 거리, 칸 크기)
    (0.55, 0.0045),             # 시계와 줄
    (0.90, 0.0100),             # 매트, 키보드
    (math.inf, 0.0160),         # 먼 배경
)
FILL = 0.487                    # 알갱이 반지름 / 칸 크기. 이보다 작으면 틈이 보인다


def cells(pos, zone):
    """알갱이마다 들어 있는 칸의 번호. 구역이 다르면 칸도 다르다."""
    size = np.array([s for _, s in ZONES])[zone]
    g = np.floor((pos - pos.min(0)) / size[:, None]).astype(np.int64)
    span = g.max(0) + 1
    return ((zone * span[0] + g[:, 0]) * span[1] + g[:, 1]) * span[2] + g[:, 2]


def main(src: str, dst: str) -> int:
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

    away = np.linalg.norm(pos - np.array(CENTER), axis=1)
    zone = np.searchsorted([r for r, _ in ZONES], away, side="right")
    _, cell, num = np.unique(cells(pos, zone), return_inverse=True, return_counts=True)
    m = len(num)

    def mean(x):
        return np.bincount(cell, x, m) / num

    # 칸의 가운데에 가장 가까운 알갱이를 남긴다. 자리는 원래 값 그대로다
    center = np.stack([mean(pos[:, k]) for k in range(3)], 1)
    dist = ((pos - center[cell]) ** 2).sum(1)
    order = np.lexsort((dist, cell))
    first = np.r_[0, np.cumsum(num)[:-1]]
    keep = np.sort(order[first])        # 원래 순서(공간 순서)를 지켜야 잘 압축된다

    # 색은 칸 평균을 내고, 색 표에서 가장 가까운 번호로 되돌린다
    sh0 = px[meta["sh0"]["files"][0]]
    book = np.array(meta["sh0"]["codebook"])
    rank = np.argsort(book)
    mids = (book[rank][1:] + book[rank][:-1]) / 2
    for k in range(3):
        sh0[keep, k] = rank[np.searchsorted(mids, mean(book[sh0[:, k]])[cell[keep]])]

    # 반지름은 구역마다 하나. 표의 앞 칸에 적고 알갱이는 그 번호를 가리킨다 (값은 로그)
    base = math.exp(meta["scales"]["codebook"][0])
    radius = [max(base, FILL * s) for _, s in ZONES]
    meta["scales"]["codebook"] = [math.log(r) for r in radius] + [math.log(radius[-1])] * (256 - len(ZONES))
    px[meta["scales"]["files"][0]][:, :3] = zone[:, None]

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
    print(f"{n:,} -> {m:,} ({w}x{h}) · 구역별 {np.bincount(zone[keep]).tolist()}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
