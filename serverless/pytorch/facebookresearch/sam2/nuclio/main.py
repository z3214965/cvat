# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

import base64
from collections.abc import Sequence
import io
import json

import attrs
import cvat_sdk.auto_annotation as cvataa
from model_handler import Sam2Detector
from PIL import Image


class _InteractionPrompts(cvataa.InteractionPrompts):
    def __init__(
        self,
        pos_points: Sequence[tuple[float, float]],
        neg_points: Sequence[tuple[float, float]],
        bounding_box: tuple[tuple[float, float], tuple[float, float]] | None,
    ) -> None:
        self._pos_points = pos_points
        self._neg_points = neg_points
        self._bounding_box = bounding_box

    @property
    def pos_points(self) -> Sequence[tuple[float, float]]:
        return self._pos_points

    @property
    def neg_points(self) -> Sequence[tuple[float, float]]:
        return self._neg_points

    @property
    def bounding_box(
        self,
    ) -> tuple[tuple[float, float], tuple[float, float]] | None:
        return self._bounding_box


def init_context(context):
    context.logger.info("Init context...  0%")

    # MODEL_ID = "facebook/sam2-hiera-tiny"
    # MODEL_ID = "facebook/sam2-hiera-small"
    # MODEL_PATH = "/opt/nuclio/sam2.1-hiera-tiny"
    MODEL_PATH = "/opt/nuclio/sam2.1-hiera-small"
    # 包本身是否带CUDA能力（看安装包，不是看系统）
    detector = Sam2Detector(model_path=MODEL_PATH)
    context.user_data.detector = detector

    context.logger.info("Init context...100%")


def handler(context, event):
    context.logger.info("call handler")
    detector = context.user_data.detector
    data = event.body
    # 拿到base64编码的图片字符串
    # 把base64字符串解码成二进制图片字节流
    # 把二进制包成一个内存文件对象，像打开本地文件一样，但它只在内存，不写硬盘。
    buf = io.BytesIO(base64.b64decode(data["image"]))
    # 打开这个内存里的虚拟文件，得到图片对象。
    image = Image.open(buf)
    # 把图片强制转为 RGB 三通道格式。
    # image = image.convert("RGB")  #  to make sure image comes in RGB
    # CVAT 的上下文对象，这里直接构造一个空的（本脚本不用它）
    dummy_ctx = cvataa.InteractionFunctionContext()
    # 预处理图像，得到 embedding
    pp_img = detector.preprocess_image(dummy_ctx, image)

    pos_points = data.get("pos_points", [])
    neg_points=data.get("neg_points", [])
    bounding_box=data.get("obj_bbox", None)
    prompts = _InteractionPrompts(pos_points, neg_points, bounding_box)

    # 推理
    features = detector.detect(dummy_ctx, pp_img, prompts)

    # attrs.asdict 会把对象字段转换为字典字段。
    return context.Response(
        body=json.dumps([attrs.asdict(feature) for feature in features]),
        headers={},
        content_type="application/json",
        status_code=200,
    )
