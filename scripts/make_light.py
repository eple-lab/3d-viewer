"""안드로이드용으로 알갱이를 1/3 로 줄인 scene-low.sog 를 만든다.

무엇   scene.sog → scene-low.sog
하는 일 3개 중 1개만 남기고, 반지름을 sqrt(3) 배로 키운다. 점 사이는 벌어지지 않으면서
       뷰어가 잡는 GPU 텍스처가 1/3 이 된다.
근거   .sog 는 zip 이고 안의 webp 는 무손실이다. 화소 하나가 알갱이 하나라서, 화소를
       골라 다시 담으면 GPU 도 원본 .ply 도 필요 없다. 파일 안의 순서가 공간 순서라
       일정한 간격으로 뽑아도 한쪽으로 쏠리지 않는다.
이력   2026-11-14 코랩에서 scene.ply 로 만드는 방식으로 작성
       2026-12-30 로컬에서 scene.sog 로 바로 만들도록 변경 (scene.ply 는 저장소에 없다)

    uv run --no-project --with pillow --with numpy python scripts/make_light.py scene.sog scene-low.sog
"""
import io
import json
import math
import sys
import zipfile

import numpy as np
from PIL import Image

STEP = 3                    # 3,496,815 → 1,165,605
GROW = math.sqrt(STEP)      # 반지름 배수. 덮는 넓이(r² × N)를 그대로 지킨다


def main(src: str, dst: str) -> int:
    with zipfile.ZipFile(src) as z:
        meta = json.loads(z.read("meta.json"))
        if meta.get("version") != 2 or "shN" in meta:
            print("각도별 색이 없는 SOG v2 만 다룹니다.")
            return 1
        n = meta["count"]
        keep = np.arange(0, n, STEP)
        m = len(keep)
        w = math.ceil(math.sqrt(m) / 4) * 4
        h = math.ceil(m / w / 4) * 4

        out = {}
        for part in ("means", "scales", "quats", "sh0"):
            for name in meta[part]["files"]:
                px = np.asarray(Image.open(io.BytesIO(z.read(name))).convert("RGBA")).reshape(-1, 4)
                if len(px) < n:
                    print(f"{name}: 화소 {len(px):,}개가 알갱이 {n:,}개보다 적습니다.")
                    return 1
                small = np.zeros((w * h, 4), np.uint8)
                small[:, 3] = 255
                small[:m] = px[keep]
                buf = io.BytesIO()
                # exact: 투명한 화소의 색도 그대로 둔다. 색이 아니라 데이터라서 바뀌면 안 된다
                Image.fromarray(small.reshape(h, w, 4)).save(
                    buf, "WEBP", lossless=True, exact=True, quality=100, method=4)
                back = np.asarray(Image.open(io.BytesIO(buf.getvalue())).convert("RGBA"))
                if not np.array_equal(back.reshape(-1, 4), small):
                    print(f"{name}: 다시 읽은 값이 다릅니다.")
                    return 1
                out[name] = buf.getvalue()

    meta["count"] = m
    # 반지름은 로그값이라 더하기로 곱한다
    meta["scales"]["codebook"] = [v + math.log(GROW) for v in meta["scales"]["codebook"]]

    with zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED) as z:
        for name, data in out.items():
            z.writestr(name, data)
        z.writestr("meta.json", json.dumps(meta))
    print(f"{n:,} -> {m:,} ({w}x{h})")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
