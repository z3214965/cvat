# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

import dataclasses
from typing import cast

import cvat_sdk.auto_annotation as cvataa
from cvat_sdk.masks import encode_mask
from PIL import Image
import torch
from transformers import Sam2Model, Sam2Processor


@dataclasses.dataclass(frozen=True, kw_only=True)
class _PreprocessedImage:
    image_embeddings: list[torch.Tensor]
    original_sizes: torch.Tensor

class Sam2Detector:
    spec = cvataa.InteractionFunctionSpec(min_pos_points=0, min_neg_points=0, min_bounding_boxes=0)

    def __init__(self, model_path: str, **kwargs) -> None:
        # Processor = 处理器，打包了一整套**输入预处理 + 输出后处理逻辑**。没有神经网络权重文件（bin/safetensors）；
        # 它加载的是 preprocessor_config.json，只存配置参数：图像尺寸、均值方差、缩放策略等。
        self._processor = Sam2Processor.from_pretrained(model_path, local_files_only=True)
        # SAM2 的模型本体, 加载config.json、model.safetensors等
        model_tmp = Sam2Model.from_pretrained(model_path, local_files_only=True, **kwargs)
        # PACKAGE_SUPPORT_CUDA = torch.version.cuda is not None
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        # to() 它将张量移动到指定的计算设备（CPU / CUDA / MPS 等）上。
        model_tmp = model_tmp.to(device) # type: ignore
        self._model = model_tmp

        if self._model.device.type == "cuda":
            torch.set_autocast_enabled(True)
            torch.set_autocast_gpu_dtype(torch.bfloat16)
            if torch.cuda.get_device_properties(self._model.device).major >= 8:
                torch.backends.cuda.matmul.allow_tf32 = True
                torch.backends.cudnn.allow_tf32 = True

    @torch.inference_mode()
    def preprocess_image(self, context: cvataa.InteractionFunctionContext, image: Image.Image) -> _PreprocessedImage:
        """
        先把图像编码缓存下来，后面多次给同一张图加不同点提示时，可以复用这份 image_embeddings，不用反复跑图像编码器，省大量显存和耗时。
        """

        image = image.convert("RGB")
        # 原始图像做预处理，转成模型输入张量；
        inputs = self._processor(images=image, return_tensors="pt").to(self._model.device)
        # 提取图像特征
        image_embeddings = self._model.get_image_embeddings(
            cast("torch.FloatTensor", inputs["pixel_values"])
        )
        return _PreprocessedImage(
            image_embeddings=image_embeddings, original_sizes=inputs["original_sizes"]
        )

    @torch.inference_mode()
    def detect(
        self,
        context: cvataa.InteractionFunctionContext,
        pp_image: _PreprocessedImage,
        prompts: cvataa.InteractionPrompts,
    ) -> list[cvataa.InteractionResultShape]:
        if prompts.pos_points or prompts.neg_points:
            input_points = [[[*map(list, prompts.pos_points), *map(list, prompts.neg_points)]]]
            input_labels = [[[1] * len(prompts.pos_points) + [0] * len(prompts.neg_points)]]
        else:
            input_points = input_labels = None

        input_boxes = [[[*prompts.bounding_box[0], *prompts.bounding_box[1]]]] if prompts.bounding_box else None

        inputs = self._processor(
            original_sizes=pp_image.original_sizes,
            input_boxes=input_boxes,
            input_points=input_points,
            input_labels=input_labels,
            return_tensors="pt"
        ).to(self._model.device)

        outputs = self._model(image_embeddings=pp_image.image_embeddings, multimask_output=False, **inputs)

        masks = self._processor.post_process_masks(outputs.pred_masks.cpu(), pp_image.original_sizes)[0][0]

        return [
            cvataa.InteractionResultShape(type="mask", points=encode_mask(mask))
            for mask in masks
        ]
