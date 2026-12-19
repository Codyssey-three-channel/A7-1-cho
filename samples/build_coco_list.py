"""COCO val2017 주석에서 샘플용 사진 목록(coco_sources.json)을 만든다.

평소에는 실행할 필요가 없다. coco_sources.json이 레포에 이미 있고,
fetch_coco.py는 그 목록만 보고 사진을 받는다. 목록을 다시 고를 때만 쓴다.

준비 (약 240MB, 레포 밖에 둔다)
    curl -O http://images.cocodataset.org/annotations/annotations_trainval2017.zip
    unzip annotations_trainval2017.zip annotations/instances_val2017.json

실행
    python samples/build_coco_list.py /path/to/instances_val2017.json

고르는 기준
    - 라이선스가 CC BY 2.0(COCO license id 4)인 사진만. 상업 이용·변형이 허용되고 출처 표기만 하면 된다.
    - suitcase/chair/bottle 중 하나 이상이 이미지 면적의 1% 이상으로 찍힌 사진
    - 이미지 id 순으로 최대 MAX_PHOTOS장 (+ 잘라 쓰는 물체의 원본 사진은 항상 포함)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

CC_BY = 4
TARGETS = ("suitcase", "chair", "bottle")
GT_CLASSES = ("person", "suitcase", "chair", "bottle")  # 실험에서 정답과 비교하는 클래스
MAX_PHOTOS = 40

# 합성 장면에 붙여 넣을 물체(COCO annotation id). 가려짐이 적고 윤곽이 온전한 것으로 골랐다.
CUTOUTS = {
    "suitcase_teal": 1185940,
    "suitcase_blue": 1185290,
    "chair_black": 376976,
    "bottle_brown": 89896,
    "bottle_water": 95919,
}

OUT = Path(__file__).resolve().parent / "coco_sources.json"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("annotations", help="instances_val2017.json 경로")
    args = ap.parse_args()

    d = json.loads(Path(args.annotations).read_text())
    cats = {c["id"]: c["name"] for c in d["categories"]}
    imgs = {i["id"]: i for i in d["images"]}
    anns_by_img: dict[int, list[dict]] = {}
    anns_by_id = {}
    for a in d["annotations"]:
        anns_by_img.setdefault(a["image_id"], []).append(a)
        anns_by_id[a["id"]] = a

    cut_imgs = {anns_by_id[aid]["image_id"] for aid in CUTOUTS.values()}
    picked = []
    for iid in sorted(imgs):
        im = imgs[iid]
        if im["license"] != CC_BY:
            continue
        area = im["width"] * im["height"]
        hit = any(
            cats[a["category_id"]] in TARGETS and not a["iscrowd"] and a["area"] / area >= 0.01
            for a in anns_by_img.get(iid, [])
        )
        if hit and (len(picked) < MAX_PHOTOS or iid in cut_imgs):
            picked.append(iid)
    for iid in cut_imgs:
        if iid not in picked:
            picked.append(iid)

    photos = []
    for iid in sorted(picked):
        im = imgs[iid]
        w, h = im["width"], im["height"]
        gt = []
        for a in anns_by_img.get(iid, []):
            name = cats[a["category_id"]]
            if name not in GT_CLASSES or a["iscrowd"]:
                continue
            x, y, bw, bh = a["bbox"]
            gt.append({"class": name, "bbox": [round(x / w, 4), round(y / h, 4),
                                                round((x + bw) / w, 4), round((y + bh) / h, 4)]})
        photos.append({
            "file": im["file_name"],
            "coco_url": im["coco_url"],
            "flickr_url": im["flickr_url"],
            "license": "CC BY 2.0",
            "width": w,
            "height": h,
            "gt": gt,
        })

    cutouts = []
    for key, aid in CUTOUTS.items():
        a = anns_by_id[aid]
        poly = a["segmentation"][0]
        cutouts.append({
            "key": key,
            "class": cats[a["category_id"]],
            "file": imgs[a["image_id"]]["file_name"],
            "ann_id": aid,
            "polygon": [round(v, 1) for v in poly],
        })

    OUT.write_text(json.dumps({
        "source": "COCO 2017 val (https://cocodataset.org). 사진: 각 Flickr 원작자, CC BY 2.0. "
                  "주석(박스·윤곽): COCO Consortium, CC BY 4.0.",
        "photos": photos,
        "cutouts": cutouts,
    }, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(photos)} photos, {len(cutouts)} cutouts -> {OUT.name}")


if __name__ == "__main__":
    main()
