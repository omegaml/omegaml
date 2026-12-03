from flask_restx import Resource, fields

from omegaml.backends.restapi.asyncrest import AsyncResponseMixin
from omegaml.server.restapi.util import OmegaFlaskResourceMixin


def create_api(api):
    # ---- Generate ------------------------------------------------
    GenerateImageInput = api.model(
        "GenerateImageInput",
        {
            "prompt": fields.String(
                required=True,
                description="A text description of the desired image.",
            ),
            "n": fields.Integer(
                default=1,
                description="Number of images to generate (1-10).",
            ),
            "size": fields.String(
                default="1024x1024",
                description="Image size.",
                enum=["256x256", "512x512", "1024x1024", "1024x1792", "1792x1024"],
            ),
            "response_format": fields.String(
                default="url",
                description="Response format — 'url' or 'b64_json'.",
                enum=["url", "b64_json"],
            ),
            "model": fields.String(
                default="dall-e-3",
                description="Which model to use for generation.",
                enum=["dall-e-2", "dall-e-3"],
            ),
        },
    )
    GenerateImageItem = api.model(
        "GenerateImageOutput",
        {
            "url": fields.String(
                description="The URL of the generated image (if response_format=url).",
            ),
            "b64_json": fields.String(
                description="The base64-encoded image (if response_format=b64_json).",
            ),
            "revised_prompt": fields.String(
                description="The prompt that was actually used by DALL·E (may be rewritten).",
            ),
        },
    )
    GenerateImageOutput = api.model(
        "GenerateImageOutputList",
        {"data": fields.List(fields.Nested(GenerateImageItem), description="List of generated image objects")},
    )
    # ---- Edit ----------------------------------------------------
    EditImageInput = api.model(
        "EditImageRequest",
        {
            "image": fields.Raw(required=True, dataType='file', doc="image file in png or jpeg format"),
            "mask": fields.Raw(required=True, dataType='file', doc="mask in png or jpeg format"),
            "n": fields.Integer(
                default=1,
                description="Number of images to generate (1-10).",
            ),
            "size": fields.String(
                default="1024x1024",
                description="Image size for edit (256x256, 512x512, or 1024x1024).",
                enum=["256x256", "512x512", "1024x1024"],
            ),
            "response_format": fields.String(
                default="url",
                description="Response format — 'url' or 'b64_json'.",
                enum=["url", "b64_json"],
            ),
        },
    )
    # --- Full /v1/images/edit response ---------------------------
    EditImageOutput = api.model(
        "EditImageResponse",
        {
            "created": fields.Integer(
                description="Unix timestamp (seconds) when the images were created.",
            ),
            "data": fields.List(
                fields.Nested(GenerateImageItem),
                description="List of edited/generated image objects.",
            ),
        },
    )

    @api.route(
        '/api/openai/v1/images/generations',
        defaults={'action': 'generate_image', 'model_id': '_query_'},
        methods=['POST'],
        endpoint='openai_images_generate',
    )
    class ImageGenerateResource(OmegaFlaskResourceMixin, AsyncResponseMixin, Resource):
        """Generate images from a text prompt."""

        @api.doc('generate image from a prompt')
        @api.expect(GenerateImageInput)
        @api.marshal_with(GenerateImageOutput, code=200)
        @api.response(200, "Success")
        @api.response(400, "Bad request / validation error")
        @api.response(401, "Unauthorized / invalid API key")
        @api.response(429, "Rate-limited")
        def post(self, model_id, action=None):
            return self.create_response_from_resource('_generic_model_resource', action, 'model', model_id, raw=True)

    @api.route(
        '/api/openai/v1/images/edits',
        defaults={'action': 'edit_image', 'model_id': '_query_'},
        methods=['POST'],
        endpoint='openai_images_edit',
    )
    class ImageEditResource(OmegaFlaskResourceMixin, AsyncResponseMixin, Resource):
        """Edit an existing image using a mask and prompt."""

        @api.expect(EditImageInput)
        @api.marshal_with(EditImageOutput, code=200)
        @api.response(200, "Success")
        @api.response(400, "Bad request / validation error")
        @api.response(401, "Unauthorized / invalid API key")
        @api.response(429, "Rate-limited")
        def post(self, model_id, action=None):
            return self.create_response_from_resource('_generic_model_resource', action, 'model', model_id, raw=True)
