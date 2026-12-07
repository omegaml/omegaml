from io import BytesIO
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from omegaml.backends.genai.modality.multicontent import extract_base64, is_base64
from omegaml.backends.genai.providers import MultimodalProvider
from omegaml.backends.genai.strategy.mixinbase import ConversationModelMixinBase


class ImagesMixin(ConversationModelMixinBase):
    def generate_image(
        self,
        prompt: str,
        n: int = 1,
        size: Literal["256x256", "512x512", "1024x1024"] = "256x256",
        steps: int = 4,
        response_format: Literal["url", "b64_json"] = "b64_json",
        style: Literal["vivid", "natural"] | None = None,
        quality: Literal["standard", "hd"] | None = None,
        dataset=None,
        data_store=None,
        output_path=None,
        raw: bool = False,
        **kwargs,
    ) -> dict | list[dict] | list[bytes] | list[str]:
        """
        Generate images based on the provided text prompt.

        Args:
            prompt (str): A text description of the image to generate.
            n (int): The number of images to generate. Default is 1.
            size (Literal["256x256", "512x512", "1024x1024"]): The resolution of the generated images.
                Options are "256x256", "512x512", and "1024x1024". Default is "256x256".
            steps (int): The number of inference/denoising steps for the generation process.
                Higher values may improve quality but take longer. Default is 4.
            response_format (Literal["url", "b64_json"]): The format in which the generated images
                should be returned. "url" returns a list of image URLs. "b64_json" returns a list
                of dictionaries containing base64-encoded image data. Default is "b64_json".
            style (Literal["vivid", "natural"] | None): The style of the generated image.
                Options are "vivid" (creative, realistic) or "natural" (more natural, less stylized).
                Default is None.
            quality (Literal["standard", "hd"] | None): The quality tier of the generated image.
                Options are "standard" or "hd" (high definition). Default is None.
            dataset (str): optional, the name of the output file in om.dataset, mutually exclusive with output_path
            data_store (OmegaStore): optional, the om.datasets store, defaults to self.data_store
            output_path (str|Path): optional, the fully qualified filename for the output file, prefer dataset for efficiency

            raw (bool): If True, returns the raw API response object. If False, returns parsed data
                based on the response_format. Default is False.
            **kwargs (dict): Additional keyword arguments passed to the underlying API request.

        Returns:
            dict|list: {'data': ['b64_json': ... | 'url': ...]} if raw is True, else the list of images
        """
        if dataset is not None:
            data_store = data_store or self.data_store
            assert data_store is not None, f"need a datastore to save image file to {dataset}"
        kwargs.update(model=self.model)
        for k in ('n', 'size', 'steps', 'response_format', 'quality', 'size', 'style'):
            if v := locals().get(k):
                kwargs.update(**{k: v})
        kwargs.update(self.strategy.get('generate_image', {}))
        messages = [{'role': 'user', 'prompt': prompt}]
        conversation_id = uuid4().hex
        self.pipeline(method='prepare', prompt=prompt, **kwargs)
        self.eval_guardrails(messages, 'input', conversation_id=conversation_id)
        self.pipeline(method='generate_image', prompt=prompt, **kwargs)
        provider = cast(MultimodalProvider, self.provider)
        resp = self.pipeline(method='generate_image', prompt=prompt, **kwargs) or provider.generate_image(
            prompt, **kwargs
        )
        self._track_usage(resp, conversation_id)
        self.pipeline(method='process', image_response=resp, **kwargs)
        self._log_events('generate_image', conversation_id, resp)
        self.eval_guardrails(messages + [resp], 'response', conversation_id=conversation_id)
        if not raw or dataset is not None:
            images = self._process_images(resp, dataset=dataset, data_store=data_store, output_path=output_path)
            self.eval_guardrails(messages + [images], 'output', conversation_id=conversation_id)
        self._log_events('generate_image', conversation_id, resp)
        self._track_usage(resp, conversation_id)
        return resp if raw else images

    def edit_image(
        self,
        prompt: str,
        image: Path | bytes | Any,
        n: int = 1,
        size: Literal["256x256", "512x512", "1024x1024"] = "256x256",
        steps: int = 4,
        response_format: Literal["url", "b64_json"] = "b64_json",
        style: Literal["vivid", "natural"] | None = None,
        quality: Literal["standard", "hd"] | None = None,
        mask: Path | bytes | Any = None,
        dataset=None,
        data_store=None,
        output_path=None,
        raw: bool = False,
        **kwargs,
    ) -> dict | list[dict] | list[bytes] | list[str]:
        """
        Edit images based on the provided text prompt.

        Args:
            image (Path|dataset|bytes): path to image file, dataset name in om.datasets or bytes
            mask (Path|dataset|bytes): path to image file, dataset name in om.datasets or bytes
            prompt (str): A text description of the image to generate.
            n (int): The number of images to generate. Default is 1.
            size (Literal["256x256", "512x512", "1024x1024"]): The resolution of the generated images.
                Options are "256x256", "512x512", and "1024x1024". Default is "256x256".
            steps (int): The number of inference/denoising steps for the generation process.
                Higher values may improve quality but take longer. Default is 4.
            response_format (Literal["url", "b64_json"]): The format in which the generated images
                should be returned. "url" returns a list of image URLs. "b64_json" returns a list
                of dictionaries containing base64-encoded image data. Default is "b64_json".
            style (Literal["vivid", "natural"] | None): The style of the generated image.
                Options are "vivid" (creative, realistic) or "natural" (more natural, less stylized).
                Default is None.
            quality (Literal["standard", "hd"] | None): The quality tier of the generated image.
                Options are "standard" or "hd" (high definition). Default is None.
            dataset (str): optional, the name of the output file in om.dataset, mutually exclusive with output_path
            data_store (OmegaStore): optional, the om.datasets store, defaults to self.data_store
            output_path (str|Path): optional, the fully qualified filename for the output file, prefer dataset for efficiency
            raw (bool): If True, returns the raw API response object. If False, returns parsed data
                based on the response_format. Default is False.
            **kwargs (dict): Additional keyword arguments passed to the underlying API request.

        Returns:
            dict|list: {'data': ['b64_json': ... | 'url': ...]} if raw is True, else the list of images
        """
        if dataset is not None:
            data_store = data_store or self.data_store
            assert data_store is not None, f"need a datastore to save image file to {dataset}"
        kwargs.update(model=self.model)
        for k in ('n', 'size', 'steps', 'response_format', 'quality', 'size', 'style'):
            if v := locals().get(k):
                kwargs.update(**{k: v})
        kwargs.update(self.strategy.get('edit_image', {}))
        messages = [{'role': 'user', 'prompt': prompt, 'image': image}]
        conversation_id = uuid4().hex
        self.eval_guardrails(messages, 'input', conversation_id=conversation_id)
        self.pipeline(method='prepare', image=image, prompt=prompt, **kwargs)
        # see if we can read from the datastore
        maybe_dataset = isinstance(image, str) and not is_base64(image)
        is_dataset = maybe_dataset and data_store and image in data_store
        image = data_store.get(image) if is_dataset else image
        # see if we can read from the datastore
        maybe_dataset = isinstance(mask, str) and not is_base64(mask)
        is_dataset = maybe_dataset and data_store and mask in data_store
        mask = data_store.get(mask) if is_dataset else mask
        # process
        self.pipeline(method='edit_image', image=image, prompt=prompt, **kwargs)
        provider = cast(MultimodalProvider, self.provider)
        resp = (
            self.pipeline(method='edit_image', prompt=prompt, image=image, mask=mask, **kwargs),
            provider.edit_image(prompt, image, mask=mask, **kwargs),
        )
        self.pipeline(method='process', image_response=resp, **kwargs)
        self.eval_guardrails(messages + [resp], 'response', conversation_id=conversation_id)
        if not raw or dataset is not None:
            images = self._process_images(resp, dataset=dataset, data_store=data_store, output_path=output_path)
            self.eval_guardrails(messages + [images], 'output', conversation_id=conversation_id)
        self._log_events('edit_image', conversation_id, resp)
        self._track_usage(resp, conversation_id)
        return resp if raw else images

    def _process_images(self, resp, dataset, data_store, output_path):
        data = resp.get('data', [])
        images = [extract_base64(item.get('b64_json') or item.get('url')) or item.get('url') for item in data]
        if dataset is not None:
            datasets = []
            for i, item in enumerate(images):
                cur_dataset = f'{dataset}-{i}' if len(images) > 1 else dataset
                meta = data_store.put(BytesIO(item), cur_dataset, replace=True)
                datasets.append(meta)
            images = datasets
        elif output_path is not None:
            files = []
            for i, item in enumerate(images):
                cur_dataset = Path(output_path) / (f'image-{i}.png' if len(images) > 1 else 'image.png')
                with open(Path(cur_dataset), 'rb') as f:
                    f.write(item)
                    files.append(cur_dataset)
            images = files

        return images
