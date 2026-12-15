from omegaml.backends.virtualobj import virtualobj


@virtualobj
def nim_synthesize(method=None, model=None, **kwargs):
    from omegaml.backends.genai.providers import MultimodalProvider

    class NIMProvider(MultimodalProvider):
        def speech(self, text, model=None, language=None, voice=None, mood=None, speaker=None, **kwargs):
            import requests

            import omegaml as om

            if not language or language == 'en':
                voice_language = 'EN-US'
                model_language = 'en-US'
            else:
                voice_language = f'{language}-{language}'.upper()
                model_language = f'{language.lower()}-{language.upper()}'
            speaker = speaker or 'Aria'
            voice = f'Magpie-Multilingual.{voice_language}.{speaker}' + (f'.{mood}' if mood else '')
            om.logger.info(
                f'NIMProvider.speech: {self.base_url} {text} {model} {language} {speaker} {mood} => {voice} '
            )
            resp = requests.post(
                f'{self.base_url}/audio/synthesize',
                data={
                    'text': text,
                    'voice': voice,
                    'language': model_language,
                },
            )
            resp.raise_for_status()
            return resp.content

    if method == 'prepare':
        provider = NIMProvider(model.api_key, model.base_url)
        model.provider.speech = provider.speech
