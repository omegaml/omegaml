# consider alternative using pushpin
import json
import logging
import threading
from datetime import datetime, timedelta
from hashlib import pbkdf2_hmac
from time import sleep
from uuid import uuid4

from flask import Blueprint, Response, abort, current_app, request
from jose import jwe

from omegaml.backends.restapi.streamable import StreamableResourceMixin
from omegaml.util import utcnow

TOKEN_TIMEOUT = 3600  # timeout in seconds
logger = logging.getLogger(__name__)

bp = Blueprint('ssechat', __name__)
context = threading.local()


class Streamable(StreamableResourceMixin):
    def __init__(self, om, *args, streamer=False, **kwargs):
        """initialize the streamable resource

        Args:
            om (Omega): the omega instance
            *args: further args
            streamer (str): the streamer to use, 'inline' or 'ssechat)
            **kwargs: further kwargs
        """
        streamer = streamer or 'inline'
        self.om = om
        super().__init__(*args, streamer=streamer, **kwargs)


def get_auth_env():
    from omegaml.client.auth import AuthenticationEnv

    return AuthenticationEnv.active()


def authorized(fn):
    """decorator to authorize views

    Checks stream authorization headers (crumbs), aborts with HTTP 401 if not present or could not
    be authenticated. Otherwise calls the view function as is.

    Usage:
        @app.route('/foo')
        @authorized
        def myview():
            return ...
    """

    # api backend:
    # -- must set a salt (e.g. random 16 byte id is the salt)
    # -- derive a key from a shared password + salt, env.OMEGA_EVENTS_KEY
    # -- encode the session_id (= task id) using a JWE payload
    # -- the payload should contain the creation datetime + timeout
    # sse server:
    # -- get the salt
    # -- derive key from shared password + salt
    # -- decode the JWE payload and get the session_id
    # -- check on creation datetime + timeout < current time
    # this way we have a secure transfer from the backend to the sse server
    # -- even if the encrypted payload gets stolen, it can't be decoded without the shared password
    # -- using a salt means every payload results in a different cipher text, even if the payload is the same
    # -- the JWE can't be modified because it is signed
    # -- token becomes useless after timeout
    # how to specify the token
    # -- either 'Stream-Token' header or 'stream-token' cookie, cookie takes preference
    # -- not all clients support a cookie jar, so they can send the stream-token header instead
    # -- this is also more compatible with reverse proxies which typically can add headers to redirect, not cookies
    # -- see RFC 6265 on ambient authority and redirect handling
    # Originally, /chat/completions responded with 307 + Set-Cookie only
    # - this was implemented according to RFC 6265bis, s5.3 (SHOULD handle Set-Cookies for 307)
    # - new uses the Stream-Token header as session_id:token (both scoped to the particular stream)
    # Rationale:
    # - not all clients support sending Cookies on redirects (e.g. nodejs does not)
    # - headers are compatible with reverse proxies so this can be handled transparently for clients
    # - no security impact as the token is encrypted the same way as the cookie was
    # - we will not implement a solution with ?request args as recommened by RFC6265, s.8.2 suggests as
    #   which arguably is worse

    def decode_payload():
        session_id, token = (
            request.cookies.get('stream-token') or request.headers.get('stream-token') or 'invalid:invalid'
        ).split(':', 1)
        key = pbkdf2_hmac(
            'sha256', Streamable.SECRET_KEY.encode('utf-8'), str(session_id).encode('utf-8'), Streamable.PBKDF_ITER
        )
        try:
            payload = json.loads(jwe.decrypt(token, key))
        finally:
            logger.debug('headers %s', request.headers)
            logger.debug('key %s', key)
            logger.debug('token %s', token)
        logger.debug('payload %s', payload)
        return session_id, payload

    def verify(session_id, payload):
        # verify session validity
        # -- request must be within timeout period
        # -- must provide a valid session id
        context.request_initiated = datetime.fromisoformat(payload.get('created', utcnow().isoformat()))
        context.request_timeout = context.request_initiated + timedelta(seconds=TOKEN_TIMEOUT)
        context.message_valid = context.request_timeout >= utcnow()
        context.authenticated = bool(session_id)
        return context.message_valid and context.authenticated

    def get_authorization():
        auth_header = request.headers.get('Authorization')
        kind, token = auth_header.split(' ') if auth_header else ('', '')
        if kind.lower() not in ('bearer', 'apikey'):
            token = ''
        elif ':' in token and '.' not in token:
            # ':' => means we have userid:apikey
            # not '.' => means we don't have a jwt
            # we only want the apikey
            token = token.split(':', 1)[-1]
        return token

    def inner(*args, **kwargs):
        # -- authorize request, decode payload
        try:
            auth_token = get_authorization()
            session_id, payload = decode_payload()
            verified = verify(session_id, payload)
        except Exception as e:
            verified = False
            session_id = None
            message = str(e)
            auth_token = None
            userid = None
            payload = None
            logger.error(f'failed authorization due to {e}')
            logger.debug(f'failed authorization due to {e}', exc_info=True)
        else:
            message = f'token verified {verified}'
            userid = payload.get('userid')
            # -- userid and qualifier included in redirection
            # -- apikey in authorization header
            # -- session id from stream headers (crumbs)
            # -- payload decoded from JWE token
        if not verified:
            abort(401, description=message)
        # -- establish omega session
        try:
            auth_env = get_auth_env()
            context.userid = userid
            context.apikey = auth_token
            context.qualifier = payload.get('qualifier')
            context.om = auth_env.get_omega_from_apikey(context.userid, context.apikey, qualifier=context.qualifier)
        except Exception as e:
            verified = False
            message = str(e)
            payload = None
            logger.error(f'failed get_omega_from_apikey session due to {e}')
            logger.debug(f'failed get_omega_from_apikey session due to {e}', exc_info=True)
        if not verified:
            abort(401, description=message)
        context.session_id = session_id
        context.payload = payload
        current_app.logger.info('session: %s is verified %s for user %s', session_id, verified, context.userid)
        # -- process view
        return fn(*args, **kwargs)

    def _task(session_id):
        class DummyTask:
            def __init__(self, id=None):
                self.system_kwargs = {}
                self.id = id or uuid4().hex

        return DummyTask(session_id)

    return inner


def sse_json(fn):
    """convert generator result to valid HTTP server-side event (SSE)

    Usage:
        decorate a generator function as @sse_json, it will convert
        the data returned to a json-formatted SSE data message

        @sse_json
        def myfunc:
            for data in buffer:
                yield data # must be a dict

    See Also:
        https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events#sending_events_from_the_server
    """

    def inner(*args, **kwargs):
        for data in fn(*args, **kwargs):
            message = json.dumps(data)
            yield f"data: {message}\n\n"
            logger.debug("sent:stream_result chunk sent: %s", data)

    return inner


@sse_json
def stream_result(key):
    streamable = Streamable(context.om, streamer='inline')
    yield from streamable.prepare_streaming_result(stream=key, raw=True)


@bp.route('/events/chat/completions', methods=['GET', 'POST'])
@authorized
def events_chat_completions():
    payload = context.payload
    stream = payload.get('stream')
    return Response(stream_result(stream), content_type='text/event-stream')


@bp.route('/test')
def perftest():
    # use this to test performance of threaded v.s. unthreaded
    # -- threaded=False will increase p50 latency per request
    # -- threaded=True will keep p99 latency at approx 1.0s
    # usage:
    #    $ python ssechat.py
    #    $ ali http://localhost:5001/test -r 50
    # -- ali source: https://github.com/nakabonne/ali
    # this will send 50 requests/second
    sleep(1.0)
    return 'OK'
