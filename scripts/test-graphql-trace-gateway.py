import asyncio
from pathlib import Path

from aiohttp import ClientSession, WSMsgType, web
from aiohttp.test_utils import TestServer
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from importlib import import_module
from tempfile import TemporaryDirectory
import sys

import yaml


def load_gateway(directory):
  manifests = Path(__file__).resolve().parents[1] / 'manifests'
  for manifest, source in [
      ('graphql-trace-gateway.yaml', 'ingress.py'),
      ('graphql-operation-tracing.yaml', 'operation_tracing.py'),
  ]:
    objects = yaml.safe_load_all((manifests / manifest).read_text())
    config = next(obj for obj in objects if obj['kind'] == 'ConfigMap')
    (Path(directory) / source).write_text(config['data'][source])
  sys.path.insert(0, directory)
  try:
    return import_module('ingress')
  finally:
    sys.path.remove(directory)

SESSION = '55883388-b582-4800-8448-dead08001111'
SECRET = 'must-never-be-in-a-span'

async def test(ingress):
  exporter = InMemorySpanExporter()
  provider = TracerProvider()
  provider.add_span_processor(SimpleSpanProcessor(exporter))
  ingress.tracing.TRACER = provider.get_tracer('test')
  received = []

  async def upstream(request):
    if request.headers.get('Upgrade', '').lower() == 'websocket':
      socket = web.WebSocketResponse(protocols=('graphql-transport-ws', 'graphql-ws'))
      await socket.prepare(request)
      watched = {}
      async for message in socket:
        body = message.json()
        received.append(body)
        if body['type'] == 'connection_init':
          if body.get('payload') == {'denied': True}:
            await socket.close(code=4401, message=b'unauthorized')
            break
          await socket.send_json({'type': 'connection_ack'})
        elif body['type'] == 'subscribe':
          watched[body['id']] = body
          if len(watched) == 2:
            for identifier in watched:
              await socket.send_json({'id': identifier, 'type': 'next', 'payload': {
                'data': {'value': identifier}, 'extensions': {'origin': 'existing'}}})
          elif body['id'] == 'async':
            await socket.send_json({'id': 'async', 'type': 'next', 'payload': {'data': {'accepted': True}}})
        elif body['type'] == 'ping':
          await socket.send_json({'type': 'pong'})
      return socket
    return web.json_response({'path': request.path, 'query': str(request.rel_url.query),
                              'body': await request.text(), 'auth': request.headers.get('Authorization')},
                             headers={'X-Upstream': 'preserved'}, status=200)

  mock = web.Application()
  mock.router.add_route('*', '/{path:.*}', upstream)
  async with TestServer(mock) as engine:
    async with TestServer(ingress.application(str(engine.make_url('/')))) as gateway:
      async with ClientSession() as client:
        async with client.post(gateway.make_url('/v1/graphql?operationName=HttpOperation'),
            data=SECRET, headers={'Authorization': 'Bearer ' + SECRET, 'Baggage': 'suncoast.rum_session_id=' + SESSION}) as http:
          assert http.headers['X-Upstream'] == 'preserved'
          assert await http.json() == {'path': '/v1/graphql', 'query': "<MultiDictProxy('operationName': 'HttpOperation')>",
                                       'body': SECRET, 'auth': 'Bearer ' + SECRET}
        async with client.ws_connect(gateway.make_url('/v1/graphql'), protocols=('graphql-transport-ws',)) as ws:
          assert ws.protocol == 'graphql-transport-ws'
          init = {'type': 'connection_init', 'payload': {'headers': {
            'Authorization': 'Bearer ' + SECRET, 'baggage': 'suncoast.rum_session_id=' + SESSION}}}
          await ws.send_json(init)
          assert (await ws.receive_json())['type'] == 'connection_ack'
          receipts = {}
          for identifier in ['query', 'subscription']:
            await ws.send_json({'id': identifier, 'type': 'subscribe', 'payload': {
              'query': SECRET, 'operationName': identifier, 'variables': {'arg': SECRET},
            }})
          for _ in range(2):
            response = await ws.receive_json()
            payload = response['payload']
            assert payload['data']['value'] == response['id']
            assert payload['extensions']['origin'] == 'existing'
            link = payload['extensions']['suncoast_trace']
            assert link['rum_session_id'] == SESSION
            receipts[response['id']] = link['trace_id']
          await ws.send_json({'type': 'ping'})
          assert (await ws.receive_json())['type'] == 'pong'
          assert receipts['query'] != receipts['subscription']
          assert received[0] == init
          await ws.send_json({'id': 'async', 'type': 'subscribe', 'payload': {
            'query': 'mutation Work($job:json!) { accepted: publish_async_request(input:$job) }',
            'operationName': 'Work',
            'variables': {'job': {'request_id': 'mock', 'payload': {'value': SECRET}}},
          }})
          accepted = (await ws.receive_json())['payload']
          assert accepted['data'] == {'accepted': True}
          queued = received[-1]['payload']['variables']['job']
          assert queued['payload'] == {'value': SECRET}
          parent = queued['_suncoast_operation_traceparent']
          assert parent.split('-')[1] == accepted['extensions']['suncoast_trace']['trace_id']
          receipts['Work'] = parent.split('-')[1]
        async with client.ws_connect(gateway.make_url('/v1/graphql'), protocols=('graphql-transport-ws',)) as ws:
          await ws.send_json({'type': 'connection_init', 'payload': {'denied': True}})
          assert (await ws.receive()).type == WSMsgType.CLOSE
          assert ws.close_code == 4401
        async with client.get(gateway.make_url('/healthz')) as response:
          assert response.status == 200
  spans = exporter.get_finished_spans()
  assert [span.name for span in spans] == ['HttpOperation', 'query', 'subscription', 'Work'], [span.name for span in spans]
  assert all(span.attributes['suncoast.rum_session_id'] == SESSION for span in spans)
  assert all(SECRET not in repr(span.attributes) for span in spans)
  assert {span.name: f'{span.context.trace_id:032x}' for span in spans if span.name != 'HttpOperation'} == receipts
  print('Verified HTTP forwarding, multiplexed WebSocket operations, RUM and outbox linkage, auth close, and telemetry redaction.')

if __name__ == '__main__':
  with TemporaryDirectory() as directory:
    asyncio.run(test(load_gateway(directory)))
