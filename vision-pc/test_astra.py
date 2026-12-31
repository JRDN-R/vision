"""Offline account, payload and background-worker checks for Astra 6.3."""
import json
import unittest
from unittest.mock import patch

import sessions
import test_venture
from model_parameters import ASTRA_63, profile


class AstraTests(unittest.TestCase):
    setUpClass = classmethod(test_venture.VentureTests.setUpClass.__func__)
    token = test_venture.VentureTests.token
    headers = test_venture.VentureTests.headers
    setUp = test_venture.VentureTests.setUp
    tearDown = test_venture.VentureTests.tearDown

    def turn(self, opts, **changes):
        options = dict(model=ASTRA_63, clientRequestId='astra-turn', message='Plan {{ project }}',
                       maxOutputTokens=128000, runOptions=opts)
        options.update(changes)
        return self.client.post('/api/projects/'+self.cid+'/runs', headers=self.a,
                                data={'options': json.dumps(options)})

    def test_round_trip_and_exact_request(self):
        opts = dict(mode='standard', effort='max', verbosity='high', webSearch=True, codeInterpreter=True,
                    saveToPC=True, serviceTier='fast', textFormat='json_object', summary='off',
                    variables={'project': 'Vision', 'unused': 'not sent'})
        body = dict(model=ASTRA_63, runOptions=opts, maxOutputTokens=128000)
        saved = self.client.patch(self.path, headers=self.a, json=dict(settings=body, revision=1))
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(self.client.get(self.path, headers=self.a).json['conversation']['settings']['runOptions'], opts)
        accepted = self.turn(opts)
        self.assertEqual(accepted.status_code, 202, accepted.json)
        self.assertNotIn('variables', accepted.json['runOptions'])
        row = self.service.row(accepted.json['runId'])
        self.assertTrue(self.service.context.tools_supported(row))
        self.assertEqual(profile(row['model'])['context'], 1050000)
        self.assertEqual(profile(row['model'])['maxInput'], 922000)
        payload = self.service.prepare_payload(row, 'test-key')
        self.assertEqual(payload['model'], ASTRA_63)
        self.assertEqual(payload['max_output_tokens'], 128000)
        self.assertEqual(payload['service_tier'], 'fast')
        self.assertEqual(payload['reasoning'], dict(mode='standard', effort='max'))
        self.assertEqual(payload['text'], dict(format={'type': 'json_object'}, verbosity='high'))
        self.assertIn('JSON object', payload['instructions'])
        self.assertEqual(payload['input'][0]['content'][0]['text'], 'Plan Vision')
        self.assertEqual([t['type'] for t in payload['tools']], ['code_interpreter', 'web_search'])
        self.assertNotIn('saveToPC', payload)
        self.assertNotIn('not sent', json.dumps(payload))

    def test_invalid_options_never_enter_queue(self):
        for opts in [dict(mode='pro'), dict(mode='persistent', effort='max'), dict(effort='none'),
                     dict(effort='minimal'), dict(serviceTier='ultrafast'), dict(textFormat='html'),
                     dict(summary='raw'), dict(saveToPC=1), dict(saveToPC=True, codeInterpreter=False),
                     dict(variables={'1name': 'test'}), dict(variables={'name': 'x'*501}),
                     dict(variables={'value': False}), dict(variables={'x'+str(i): '' for i in range(13)}),
                     dict(variables={'value': 'bad\0data'}), dict(variables=[]), dict(localShell=True)]:
            result = self.turn(opts)
            self.assertEqual(result.status_code, 400, (opts, result.json))
        for limit in (511, 128001):
            self.assertEqual(self.turn({}, maxOutputTokens=limit).status_code, 400)
        self.assertEqual(self.turn(dict(variables={'x': 'y'*500}), message='{{x}}'*101).status_code, 400)
        self.assertEqual(self.turn(dict(mode='persistent'), model='gpt-6-astra').status_code, 400)
        self.assertEqual(self.turn(dict(serviceTier='fast'), model='custom-id').status_code, 400)
        self.assertFalse(self.service.work_once())

    def test_substitution_happens_once_even_on_regenerate(self):
        opts = dict(variables=dict(project='{{other}}', other='never substituted'))
        first = self.turn(opts, message='Plan {{ project }} and {{unknown}}').json
        self.assertEqual(first['message'], 'Plan {{other}} and {{unknown}}')
        self.service.update(first['runId'], status='completed', text='OK')
        retry = self.turn(opts, clientRequestId='second-try', retryOf=first['runId'], message=first['message'])
        self.assertEqual(retry.status_code, 202, retry.json)
        self.assertEqual(retry.json['message'], first['message'])

    def test_missing_model_defaults_to_astra_and_off_omits_summary(self):
        accepted = self.turn(dict(summary='off', textFormat='text'), model=None)
        self.assertEqual(accepted.status_code, 202, accepted.json)
        self.assertEqual(accepted.json['model'], ASTRA_63)
        payload = self.service.prepare_payload(self.service.row(accepted.json['runId']), 'test-key')
        self.assertNotIn('reasoning', payload)
        self.assertNotIn('service_tier', payload)
        self.assertEqual(payload['text'], {'format': {'type': 'text'}})

    def test_persistent_cancel_wakes_worker_without_new_submission(self):
        rid = self.turn(dict(mode='persistent')).json['runId']
        active = dict(id='resp_test', status='in_progress')
        with patch.object(self.service, 'call_json', side_effect=[
                dict(id='cntr_test'), active, active, dict(active, status='cancelled'), dict(data=[])]) as api:
            self.assertTrue(self.service.work_once())
            self.assertFalse(self.service.work_once())
            cancelled = self.client.post(f'/api/projects/{self.cid}/runs/{rid}/cancel', headers=self.a)
            self.assertEqual(cancelled.status_code, 200)
            self.assertTrue(self.service.work_once())
        self.assertEqual([c.args[1:] for c in api.call_args_list], [
            ('POST','/containers'), ('POST','/responses'), ('GET','/responses/resp_test'),
            ('POST','/responses/resp_test/cancel'), ('GET','/containers/cntr_test/files')])
        self.assertEqual(self.service.snapshot(rid)['status'], 'cancelled')

    def test_persistent_polls_without_blocking_other_work_or_reposting(self):
        accepted = self.turn(dict(mode='persistent', effort='auto', serviceTier='default', codeInterpreter=False))
        self.assertEqual(accepted.status_code, 202, accepted.json)
        rid = accepted.json['runId']
        results = [dict(id='resp_1', status='queued'), dict(id='resp_1', status='in_progress'),
                   dict(id='resp_1', status='completed', output=[dict(type='message', content=[
                       dict(type='output_text', text='Done')])])]
        with patch.object(self.service, 'call_json', side_effect=results) as api:
            self.assertTrue(self.service.work_once())
            payload = api.call_args.kwargs['json']
            self.assertFalse(payload['stream'])
            self.assertTrue(payload['background'])
            self.assertEqual(payload['service_tier'], 'default')
            self.assertEqual(payload['tools'], [{'type': 'clock'}])
            self.assertEqual(payload['reasoning'], dict(summary='auto', experimental=dict(persistent=dict(deadline='24h'))))
            self.assertFalse(self.service.work_once())
            self.service.recover()
            self.assertTrue(self.service.work_once())
            self.assertFalse(self.service.work_once())
            self.service.update(rid, next_attempt=0)
            self.assertTrue(self.service.work_once())
        self.assertEqual([call.args[1:] for call in api.call_args_list],
                         [('POST', '/responses'), ('GET', '/responses/resp_1'), ('GET', '/responses/resp_1')])
        self.assertEqual(self.service.snapshot(rid)['text'], 'Done')

    def test_summary_and_usage_belong_to_current_response(self):
        row = dict(status='in_progress', model=ASTRA_63, response_id='resp_2')
        live = dict(responseId='resp_1', inputTokens=39, inputSource='provider-count')
        row['venture_live_json'] = json.dumps(live)
        self.assertEqual(sessions.response_details(row, {}, {}), {})
        row['venture_live_json'] = json.dumps(dict(live, responseId='resp_2'))
        self.assertEqual(sessions.response_details(row, {}, {})['tokenUsage'], dict(inputTokens=39))
        response = dict(usage=dict(input_tokens=40, output_tokens=15, output_tokens_details=dict(reasoning_tokens=9)),
                        output=[dict(type='reasoning', summary=[dict(type='summary_text', text='Checked the file.'),
                                                               dict(type='other', text='excluded')])])
        details = sessions.response_details(row, response, {})
        self.assertEqual(details['tokenUsage'], dict(inputTokens=40, outputTokens=15, reasoningTokens=9))
        self.assertEqual(details['reasoningSummary'], 'Checked the file.')
        self.assertNotIn('reasoningSummary', sessions.response_details(row, response, dict(summary='off')))


if __name__ == '__main__':
    unittest.main()
