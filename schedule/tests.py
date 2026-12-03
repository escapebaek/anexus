from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

import json

from .models import SurgerySchedule, PatientMemo
from .views import build_board, status_group, update_schedules_from_records

from unittest import mock as _mock

# 표 업로드 중 '예상 시간 열 찾기' AI 호출은 기본으로 끔 (서버 환경에 실제 키가 있어도 테스트가 밖으로 나가지 않게)
_no_ai_columns = _mock.patch('schedule.views.find_duration_column', return_value=None)


def setUpModule():
    _no_ai_columns.start()


def tearDownModule():
    _no_ai_columns.stop()


def make(user, room, time_slot, status='예정', name='환자', surgery='Op', info='12345678 (M/40)', **extra):
    extra.setdefault('duration', 60)
    return SurgerySchedule.objects.create(
        user=user, date=date(2026, 8, 27), room=room, time_slot=time_slot, surgery_name=surgery,
        department='GS', surgeon='김의사', patient_name=name, patient_info=info,
        status=status, **extra,
    )


def rec(room, time_slot, name, surgery, info='', **extra):
    data = dict(date='2026-08-27', room=room, time_slot=time_slot, surgery_name=surgery, department='GS',
                surgeon='김의사', duration=60, patient_name=name, patient_info=info, status='예정')
    data.update(extra)
    return data


class BoardTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')

    def board(self):
        return build_board(SurgerySchedule.objects.filter(user=self.user).order_by('date', 'room', 'time_slot', 'id'))

    def test_status_groups(self):
        self.assertEqual(status_group('수술중'), 'ongoing')
        self.assertEqual(status_group(' 진행중 '), 'ongoing')
        self.assertEqual(status_group('완료'), 'finished')
        self.assertEqual(status_group('예정'), 'pending')
        self.assertEqual(status_group(''), 'pending')

    def test_rooms_sorted_naturally(self):
        for room in ['P10', '110', 'P2', '102', '', '1', '301']:
            make(self.user, room, '08:00', name=room or 'none')
        self.assertEqual([r['room'] for r in self.board()['rooms']], ['1', '102', '110', '301', 'P2', 'P10', ''])

    def test_current_case_prefers_ongoing_then_pending(self):
        make(self.user, '101', '08:00', status='완료')
        make(self.user, '101', '10:00', status='예정')
        make(self.user, '101', '12:00', status='수술중')
        make(self.user, '102', '08:00', status='완료')
        make(self.user, '102', '10:00', status='예정')
        make(self.user, '103', '08:00', status='완료')
        make(self.user, '103', '10:00', status='완료')
        rooms = {r['room']: r for r in self.board()['rooms']}
        self.assertEqual((rooms['101']['state'], rooms['101']['cases'][rooms['101']['current']]['time_slot']), ('ongoing', '12:00'))
        self.assertEqual((rooms['102']['state'], rooms['102']['cases'][rooms['102']['current']]['time_slot']), ('pending', '10:00'))
        self.assertEqual((rooms['103']['state'], rooms['103']['current']), ('finished', 1))

    def test_counts(self):
        make(self.user, '101', '08:00', status='수술중')
        make(self.user, '101', '10:00', status='예정')
        make(self.user, '102', '08:00', status='완료')
        board = self.board()
        self.assertEqual(board['counts'], {'ongoing': 1, 'pending': 1, 'finished': 1, 'on_call': 0, 'hold': 0})
        self.assertEqual((board['total'], board['remaining']), (3, 2))


class DashboardViewTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        other = User.objects.create_user('other', password='x')
        make(other, '999', '08:00', name='타인환자')
        self.client.force_login(self.user)

    def test_renders_own_board_safely(self):
        make(self.user, '101', '08:00', name='</script><script>alert(1)</script>')
        res = self.client.get(reverse('schedule_dashboard'))
        self.assertEqual(res.status_code, 200)
        self.assertEqual([r['room'] for r in res.context['board']['rooms']], ['101'])
        self.assertNotContains(res, '</script><script>alert(1)')
        self.assertNotContains(res, '타인환자')

    def test_empty_board(self):
        res = self.client.get(reverse('schedule_dashboard'))
        self.assertContains(res, '등록된 수술 일정이 없습니다')


class UpdateKeepsMemoTests(TestCase):
    """스케줄 '업데이트' 시 메모가 같은 환자/수술에 그대로 남는지."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')

    def memo(self, schedule, text):
        PatientMemo.objects.create(schedule=schedule, content=text)

    def update(self, records):
        update_schedules_from_records(records, self.user, list(SurgerySchedule.objects.filter(user=self.user)))

    def memos(self):
        return {
            (s.room, s.time_slot, s.surgery_name): (s.memos.first().content if s.memos.exists() else None)
            for s in SurgerySchedule.objects.filter(user=self.user)
        }

    def test_memo_follows_patient_when_room_and_order_change(self):
        a = make(self.user, '101', '08:00', name='홍길동', surgery='TKRA', info='11111111 (M/70)')
        b = make(self.user, '102', '08:00', name='김영희', surgery='Lap chole', info='')
        self.memo(a, 'memo A')
        self.memo(b, 'memo B')
        self.update([
            rec('301', '13:00', '김영희', 'Laparoscopic cholecystectomy'),
            rec('205', '09:00', '홍길동', 'TKRA', '11111111 (M/70)'),
        ])
        self.assertEqual(self.memos(), {
            ('301', '13:00', 'Laparoscopic cholecystectomy'): 'memo B',
            ('205', '09:00', 'TKRA'): 'memo A',
        })
        self.assertEqual(SurgerySchedule.objects.filter(user=self.user).count(), 2)

    def test_same_patient_two_cases_do_not_swap_memos(self):
        lt = make(self.user, '101', '08:00', name='홍길동', surgery='TKRA (Lt)', info='11111111 (M/70)')
        rt = make(self.user, '101', '11:00', name='홍길동', surgery='TKRA (Rt)', info='11111111 (M/70)')
        self.memo(lt, 'memo Lt')
        self.memo(rt, 'memo Rt')
        # 새 파일에서는 Rt 가 먼저 오고, 방과 표기가 바뀜
        self.update([
            rec('105', '08:00', '홍길동', 'TKRA Rt', '11111111 (M/70)'),
            rec('105', '12:00', '홍길동', 'TKRA Lt', '11111111 (M/70)'),
        ])
        self.assertEqual(self.memos(), {
            ('105', '08:00', 'TKRA Rt'): 'memo Rt',
            ('105', '12:00', 'TKRA Lt'): 'memo Lt',
        })

    def test_same_name_different_registration_is_a_different_patient(self):
        old = make(self.user, '101', '08:00', name='김민준', surgery='Op', info='11111111 (M/70)')
        self.memo(old, 'memo old')
        self.update([rec('101', '08:00', '김민준', 'Op', '22222222 (M/5)')])
        self.assertEqual(self.memos(), {('101', '08:00', 'Op'): None})

    def test_anesthesiologist_never_taken_from_file(self):
        # 마취의는 현황판에서 직접 입력: 파일에 있어도 가져오지 않고, 업데이트해도 직접 넣은 값 유지
        make(self.user, '101', '08:00', name='홍길동', surgery='Op', info='', anesthesiologist='이마취')
        self.update([rec('102', '09:00', '홍길동', 'Op')])
        self.assertEqual(SurgerySchedule.objects.get(user=self.user).anesthesiologist, '이마취')
        self.update([rec('102', '09:00', '홍길동', 'Op', anesthesiologist='박마취')])
        self.assertEqual(SurgerySchedule.objects.get(user=self.user).anesthesiologist, '이마취')
        self.update([rec('103', '10:00', '김새로', 'Op', anesthesiologist='박마취')])
        self.assertEqual(SurgerySchedule.objects.get(user=self.user, patient_name='김새로').anesthesiologist, '')

    def test_cancelled_case_removed(self):
        make(self.user, '101', '08:00', name='홍길동', surgery='Op', info='')
        make(self.user, '102', '08:00', name='김영희', surgery='Op', info='')
        self.update([rec('101', '08:00', '홍길동', 'Op')])
        self.assertEqual(list(SurgerySchedule.objects.filter(user=self.user).values_list('patient_name', flat=True)), ['홍길동'])


class ApiTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.other = User.objects.create_user('other', password='x')
        self.other.is_specially_approved = True
        self.other.save()
        self.mine = make(self.user, '101', '08:00')
        self.theirs = make(self.other, '101', '08:00')
        self.client.force_login(self.user)

    def post(self, url, payload):
        return self.client.post(url, json.dumps(payload), content_type='application/json')

    def test_memo_roundtrip(self):
        url = reverse('handle_memo', args=[self.mine.id])
        self.assertEqual(self.post(url, {'content': '알레르기: PCN'}).json()['status'], 'success')
        self.assertEqual(self.post(url, {'content': '알레르기: PCN, 난삽관'}).json()['status'], 'success')
        self.assertEqual(self.client.get(url).json()['content'], '알레르기: PCN, 난삽관')
        self.assertEqual(PatientMemo.objects.filter(schedule=self.mine).count(), 1)
        board = self.client.get(reverse('schedule_dashboard')).context['board']
        self.assertEqual(board['rooms'][0]['cases'][0]['memo'], '알레르기: PCN, 난삽관')

    def test_cannot_read_or_write_other_users_memo(self):
        PatientMemo.objects.create(schedule=self.theirs, content='secret')
        url = reverse('handle_memo', args=[self.theirs.id])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.post(url, {'content': 'x'}).status_code, 404)
        self.assertEqual(PatientMemo.objects.get(schedule=self.theirs).content, 'secret')

    def test_set_anesthesiologist(self):
        res = self.post(reverse('schedule_update', args=[self.mine.id]), {'anesthesiologist': ' 이마취 '})
        self.assertEqual(res.json()['room']['cases'][0]['anesthesiologist'], '이마취')
        self.assertEqual(self.post(reverse('schedule_update', args=[self.theirs.id]), {'anesthesiologist': 'x'}).status_code, 404)

    def test_case_flags_are_per_case(self):
        nxt = make(self.user, '101', '11:00')
        url = reverse('schedule_update', args=[nxt.id])          # 당직은 뒤 수술로 번지므로 마지막 수술에
        room = self.post(url, {'on_call': True}).json()['room']
        room = self.post(reverse('schedule_update', args=[self.mine.id]), {'hold': True}).json()['room']
        self.assertEqual([(c['on_call'], c['hold']) for c in room['cases']], [(False, True), (True, False)])
        board = self.client.get(reverse('schedule_dashboard')).context['board']
        self.assertEqual((board['counts']['on_call'], board['counts']['hold']), (1, 1))
        self.post(url, {'on_call': False})
        nxt.refresh_from_db()
        self.assertFalse(nxt.on_call)
        self.assertEqual(self.post(reverse('schedule_update', args=[self.theirs.id]), {'hold': True}).status_code, 404)

    def test_invalid_status_rejected_without_partial_save(self):
        res = self.post(reverse('schedule_update', args=[self.mine.id]), {'hold': True, 'status': 'bogus'})
        self.assertEqual(res.status_code, 400)
        self.mine.refresh_from_db()
        self.assertFalse(self.mine.hold)


class ManualStatusTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)
        self.a = make(self.user, '101', '08:00', status='진행중', name='A')
        self.b = make(self.user, '101', '10:00', status='예정', name='B')
        self.c = make(self.user, '101', '12:00', status='예정', name='C')
        self.other_room = make(self.user, '102', '08:00', status='진행중', name='X')

    def set_status(self, case, status):
        res = self.client.post(reverse('schedule_update', args=[case.id]), json.dumps({'status': status}),
                               content_type='application/json')
        self.assertEqual(res.status_code, 200)
        return res.json()['room']

    def statuses(self):
        return [SurgerySchedule.objects.get(id=c.id).status for c in (self.a, self.b, self.c, self.other_room)]

    def test_complete_starts_next_case(self):
        room = self.set_status(self.a, 'finished')
        self.assertEqual(self.statuses(), ['완료', '진행중', '예정', '진행중'])
        self.assertEqual(room['cases'][room['current']]['patient_name'], 'B')

    def test_complete_does_not_auto_start_held_case(self):
        SurgerySchedule.objects.filter(id=self.b.id).update(hold=True)
        self.set_status(self.a, 'finished')
        self.assertEqual(self.statuses(), ['완료', '예정', '예정', '진행중'])

    def test_reopen_finished_case_sets_current_back_to_pending(self):
        self.set_status(self.a, 'finished')           # A 완료, B 진행중
        self.set_status(self.a, 'ongoing')            # A 다시 진행중 -> B 예정
        self.assertEqual(self.statuses(), ['진행중', '예정', '예정', '진행중'])

    def test_manual_status_survives_schedule_update(self):
        self.set_status(self.a, 'finished')
        records = [rec(r, t, n, 'Op', '12345678 (M/40)', status='예정')
                   for r, t, n in [('101', '08:00', 'A'), ('101', '10:00', 'B'), ('101', '12:00', 'C'), ('102', '08:00', 'X')]]
        update_schedules_from_records(records, self.user, list(SurgerySchedule.objects.filter(user=self.user)))
        self.assertEqual(self.statuses(), ['완료', '진행중', '예정', '예정'])


class UploadActionTests(TestCase):
    """업로드 폼: 'update' 는 메모를 유지하고, action 값이 빠져도 전체 교체되지 않아야 함."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)
        self.case = make(self.user, '101', '08:00', name='홍길동', surgery='TKRA', info='11111111 (M/70)')
        PatientMemo.objects.create(schedule=self.case, content='memo')
        SurgerySchedule.objects.filter(id=self.case.id).update(hold=True, on_call=True)

    def upload(self, **post):
        from unittest import mock
        from django.core.files.uploadedfile import SimpleUploadedFile
        records = [rec('205', '10:00', '홍길동', 'TKRA', '11111111 (M/70)')]
        with mock.patch('schedule.views.extract_schedules', return_value=records), \
                mock.patch('schedule.views.start_background', side_effect=lambda f, *a: f(*a)):
            post['file'] = SimpleUploadedFile('s.txt', '자유 형식 메모'.encode())
            return self.client.post(reverse('schedule_dashboard'), post)

    def test_missing_action_defaults_to_update(self):
        self.assertEqual(self.upload().status_code, 302)
        schedule = SurgerySchedule.objects.get(user=self.user)
        self.assertEqual((schedule.id, schedule.room), (self.case.id, '205'))
        self.assertEqual(schedule.memos.get().content, 'memo')

    def test_update_keeps_memo_and_flags(self):
        self.upload(action='update')
        self.assertEqual(PatientMemo.objects.get().content, 'memo')
        self.assertTrue(SurgerySchedule.objects.filter(user=self.user, room='205', hold=True, on_call=True).exists())

    def test_replace_clears_everything(self):
        self.upload(action='replace')
        self.assertFalse(PatientMemo.objects.exists())
        self.assertFalse(SurgerySchedule.objects.filter(user=self.user, hold=True).exists())
        self.assertEqual(SurgerySchedule.objects.get(user=self.user).room, '205')


class GeminiFallbackTests(TestCase):
    """무료 등급: 과부하(503)·한도(429)·없는 모델(404)이면 다음 무료 모델로 넘어감."""

    def run_with(self, responses):
        from unittest import mock
        from django.test import override_settings
        from . import gemini_client

        calls = []

        class Resp:
            def __init__(self, code, text='{}'):
                self.status_code, self.text = code, text

            def json(self):
                return json.loads(self.text)

        ok_body = json.dumps({'candidates': [{'content': {'parts': [{'text': json.dumps({'schedules': [rec('101', '08:00', 'A', 'Op')]})}]}}]})

        def fake_post(url, **kwargs):
            model = url.split('/models/')[1].split(':')[0]
            calls.append(model)
            code = responses[model].pop(0) if isinstance(responses[model], list) else responses[model]
            return Resp(code, ok_body if code == 200 else 'error')

        with override_settings(GEMINI_API_KEY='k', SCHEDULE_GEMINI_MODELS='', GEMINI_MODEL='m1', GEMINI_FALLBACK_MODELS='m2, m3,m1'), \
                mock.patch.object(gemini_client.requests, 'post', side_effect=fake_post), \
                mock.patch.object(gemini_client.time, 'sleep'):
            try:
                result = gemini_client.extract_schedules_from_text('data', 'f.txt')
            except gemini_client.ScheduleExtractionError as exc:
                return calls, exc
        return calls, result

    def test_overloaded_model_falls_back(self):
        calls, result = self.run_with({'m1': 503, 'm2': 200, 'm3': 200})
        self.assertEqual(calls, ['m1', 'm1', 'm2'])
        self.assertEqual(result[0]['patient_name'], 'A')

    def test_quota_and_missing_model_skip_ahead(self):
        calls, result = self.run_with({'m1': 429, 'm2': 404, 'm3': 200})
        self.assertEqual(calls, ['m1', 'm2', 'm3'])
        self.assertIsInstance(result, list)

    def test_overload_recovers_on_retry(self):
        calls, result = self.run_with({'m1': [503, 200], 'm2': 200, 'm3': 200})
        self.assertEqual(calls, ['m1', 'm1'])

    def test_all_quota_exhausted_message(self):
        calls, exc = self.run_with({'m1': 429, 'm2': 429, 'm3': 429})
        self.assertIn('AI 무료 사용 한도를 모두 써서', str(exc))

    def test_all_overloaded_message(self):
        calls, exc = self.run_with({'m1': 503, 'm2': 503, 'm3': 503})
        self.assertEqual(calls, ['m1', 'm1', 'm2', 'm2', 'm3', 'm3'])
        self.assertIn('혼잡', str(exc))

    def test_bad_key_stops_immediately(self):
        calls, exc = self.run_with({'m1': 403, 'm2': 200, 'm3': 200})
        self.assertEqual(calls, ['m1'])
        self.assertIn('API 키', str(exc))



class TableParserTests(TestCase):
    """열 이름이 있는 표 형식 파일은 AI 없이 읽음."""

    def test_template_workbook(self):
        import openpyxl
        from .table_parser import parse_workbook
        wb = openpyxl.load_workbook('schedule/surgery_schedule_template.xlsx', data_only=True)
        records = parse_workbook(wb, 'surgery_schedule_template.xlsx')
        self.assertEqual(len(records), 20)
        self.assertEqual(records[0], {
            'date': '2025-01-30', 'room': 'Rm1', 'time_slot': '8A', 'surgery_name': 'Appendectomy',
            'department': 'GS', 'surgeon': '김철수', 'anesthesiologist': '', 'anesthesia_type': '', 'duration': 60,
            'patient_name': '박나나', 'patient_info': 'F/61', 'status': '완료',
        })
        self.assertEqual(records[2]['status'], '예정')  # 대기 -> 예정

    def test_csv_with_regnum_cosurgeon_and_two_time_columns(self):
        from .table_parser import parse_delimited_text
        text = ('날짜,방,시간,과,병실,등록번호,이름,성/나이,수술명,집도의,마취의,시간,현황\n'
                '2025-06-01,E1,MD,GS,054/19,71203438,배동규,M/42,부신절제술,김남규,이마취,4:00,수술중\n'
                '2025-06-01,,,,,,,,부신절제술,박신균,,4:00,\n'
                ',,11:00,GS,,71203439,김철수,F/50,담낭절제술,김남규,,1시간 30분,\n')
        records = parse_delimited_text(text)
        self.assertEqual(len(records), 2)
        first, second = records
        self.assertEqual((first['surgeon'], first['anesthesiologist'], first['duration'], first['status']),
                         ('김남규, 박신균', '이마취', 240, '진행중'))
        self.assertEqual(first['patient_info'], '71203438 (M/42)')
        # 병합된 방/날짜 칸은 위 행 값을 이어받음
        self.assertEqual((second['room'], second['date'], second['duration']), ('E1', '2025-06-01', 90))

    def test_free_text_is_left_for_ai(self):
        from .table_parser import parse_delimited_text
        self.assertIsNone(parse_delimited_text('오늘 수술 메모\n7/25 1번방 아침 9시 - 홍길동 충수돌기절제술'))

    def test_table_upload_applies_without_ai(self):
        from unittest import mock
        from django.core.files.uploadedfile import SimpleUploadedFile
        user = get_user_model().objects.create_user('doc', password='x')
        user.is_specially_approved = True
        user.save()
        self.client.force_login(user)
        csv_bytes = '방,시간,수술명,집도의,환자명\n101,08:00,TKRA,김의사,홍길동\n'.encode('cp949')
        with mock.patch('schedule.views.extract_schedules') as ai:
            res = self.client.post(reverse('schedule_dashboard'), {'file': SimpleUploadedFile('s.csv', csv_bytes), 'action': 'update'})
        ai.assert_not_called()
        self.assertRedirects(res, reverse('schedule_dashboard'), fetch_redirect_response=False)
        self.assertEqual(SurgerySchedule.objects.get(user=user).patient_name, '홍길동')


    def test_table_still_applies_when_gemini_quota_is_exhausted(self):
        # 표 형식이 우선: 예상 시간 열을 AI 에 묻다가 Gemini 가 한도(429)여도 표는 그대로 반영되고
        # 무거운 AI 분석(extract_schedules)은 부르지 않음
        from unittest import mock
        from django.core.cache import cache
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from . import ai_client
        cache.clear()
        user = get_user_model().objects.create_user('doc2', password='x')
        user.is_specially_approved = True
        user.save()
        self.client.force_login(user)
        csv_bytes = '방,시간,수술명,집도의,환자명,기타\n101,08:00,TKRA,김의사,홍길동,90\n'.encode('cp949')
        limited = mock.Mock(status_code=429, text='{"error": {"code": 429}}')
        with override_settings(GEMINI_API_KEY='k', SCHEDULE_GEMINI_MODELS='m1'), \
                mock.patch('schedule.ai_client.requests.post', return_value=limited) as asked, \
                mock.patch('schedule.views.find_duration_column', ai_client.find_duration_column), \
                mock.patch('schedule.views.extract_schedules') as ai:
            res = self.client.post(reverse('schedule_dashboard'),
                                   {'file': SimpleUploadedFile('s.csv', csv_bytes), 'action': 'update'})
        self.assertTrue(asked.called)   # 헷갈리는 열만 AI 에 짧게 물어봄
        ai.assert_not_called()
        self.assertRedirects(res, reverse('schedule_dashboard'), fetch_redirect_response=False)
        self.assertEqual(SurgerySchedule.objects.get(user=user).surgery_name, 'TKRA')

class AiProviderTests(TestCase):
    """무료 AI 제공자: 키가 있는 것만 순서대로, 실패하면 다음 모델/제공자로."""

    def run_with(self, responses, providers='groq,openrouter,gemini', keys=None):
        from unittest import mock
        from django.test import override_settings
        from . import ai_client, gemini_client

        keys = keys if keys is not None else {'GROQ_API_KEY': 'g', 'OPENROUTER_API_KEY': 'o', 'GEMINI_API_KEY': ''}
        calls = []
        good = {'schedules': [rec('101', '08:00', 'A', 'Op')]}

        class Resp:
            def __init__(self, code, body):
                self.status_code, self.text, self._body = code, json.dumps(body), body

            def json(self):
                return self._body

        def fake_post(url, **kwargs):
            model = (kwargs.get('json') or {}).get('model', '')
            calls.append(model)
            code, content = responses.get(model, (404, None))
            body = {'choices': [{'message': {'content': content}}]} if code == 200 else {'error': 'x'}
            return Resp(code, body)

        with override_settings(SCHEDULE_AI_PROVIDERS=providers, GROQ_MODELS='g1,g2', OPENROUTER_MODELS='o1',
                               SCHEDULE_AI_TIME_BUDGET=100, **keys), \
                mock.patch.object(ai_client.requests, 'post', side_effect=fake_post), \
                mock.patch.object(gemini_client.requests, 'post', side_effect=fake_post):
            try:
                return calls, ai_client.extract_schedules('메모', 'm.txt')
            except gemini_client.ScheduleExtractionError as exc:
                return calls, exc

    def test_groq_model_fallback(self):
        calls, result = self.run_with({'g1': (429, None), 'g2': (200, json.dumps({'schedules': [rec('1', '1', 'A', 'Op')]}))})
        self.assertEqual(calls, ['g1', 'g2'])
        self.assertEqual(result[0]['patient_name'], 'A')

    def test_falls_through_to_next_provider_and_parses_fenced_json(self):
        fenced = '```json\n' + json.dumps({'schedules': [rec('1', '1', 'B', 'Op')]}) + '\n```'
        calls, result = self.run_with({'g1': (503, None), 'g2': (413, None), 'o1': (200, fenced)})
        self.assertEqual(calls, ['g1', 'g2', 'o1'])
        self.assertEqual(result[0]['patient_name'], 'B')

    def test_providers_without_keys_are_skipped(self):
        calls, result = self.run_with({'o1': (200, json.dumps({'schedules': [rec('1', '1', 'C', 'Op')]}))},
                                      keys={'GROQ_API_KEY': '', 'OPENROUTER_API_KEY': 'o', 'GEMINI_API_KEY': ''})
        self.assertEqual(calls, ['o1'])

    def test_no_keys_gives_clear_message(self):
        calls, exc = self.run_with({}, keys={'GROQ_API_KEY': '', 'OPENROUTER_API_KEY': '', 'GEMINI_API_KEY': ''})
        self.assertEqual(calls, [])
        self.assertIn('AI 를 사용할 수 없어요', str(exc))

    def test_only_gemini_configured_hints_other_keys(self):
        calls, exc = self.run_with({}, providers='groq,gemini,openrouter',
                                   keys={'GROQ_API_KEY': '', 'OPENROUTER_API_KEY': '', 'GEMINI_API_KEY': 'k'})
        self.assertIn('Gemini 만 사용 중', str(exc))
        self.assertIn('GROQ_API_KEY', str(exc))
        self.assertIn('OPENROUTER_API_KEY', str(exc))

    def test_all_fail_reports_each_provider(self):
        calls, exc = self.run_with({'g1': (429, None), 'g2': (429, None), 'o1': (503, None)})
        self.assertIn('Groq', str(exc))
        self.assertIn('OpenRouter', str(exc))


class LocalAiTests(TestCase):
    """로컬 AI (Qwen): 주소·키는 설정에서, 모델은 서버에서 자동, 생각 과정은 걷어내고 해석."""

    def setUp(self):
        from . import ai_client
        ai_client._discovered_models.clear()
        self.addCleanup(ai_client._discovered_models.clear)

    def test_schedule_extraction_via_local_ai(self):
        from unittest import mock
        from django.test import override_settings
        from . import ai_client

        posts, gets = [], []

        class Resp:
            def __init__(self, code, body):
                self.status_code, self.text, self._body = code, json.dumps(body), body

            def json(self):
                return self._body

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise ai_client.requests.HTTPError(str(self.status_code))

        answer = '<think>{"schedules": []} 고민 중</think>' + json.dumps({'schedules': [rec('101', '08:00', 'Q', 'Op')]})

        def fake_post(url, **kwargs):
            posts.append((url, kwargs['headers']['Authorization'], kwargs['json']))
            if 'response_format' in kwargs['json']:
                return Resp(400, {'error': 'response_format not supported'})
            return Resp(200, {'choices': [{'message': {'content': answer}}]})

        def fake_get(url, **kwargs):
            gets.append(url)
            return Resp(200, {'data': [{'id': 'qwen3-32b'}]})

        with override_settings(SCHEDULE_AI_PROVIDERS='localai', LOCALAI_URL='https://ai.example.ts.net/',
                               LOCALAI_API_KEY='secret', LOCALAI_MODEL='', LOCALAI_THINKING=False,
                               SCHEDULE_AI_TIME_BUDGET=100), \
                mock.patch.object(ai_client.requests, 'post', side_effect=fake_post), \
                mock.patch.object(ai_client.requests, 'get', side_effect=fake_get):
            self.assertEqual(ai_client.configured_providers(), ['localai'])
            result = ai_client.extract_schedules('메모', 'm.txt')
            self.assertEqual(ai_client.ask_json('sys', 'q'), {'schedules': [rec('101', '08:00', 'Q', 'Op')]})

        self.assertEqual(result[0]['patient_name'], 'Q')
        self.assertEqual(gets, ['https://ai.example.ts.net/v1/models'])       # 모델 이름은 한 번만 물어봄
        url, auth, first = posts[0]
        self.assertEqual((url, auth, first['model']), ('https://ai.example.ts.net/v1/chat/completions', 'Bearer secret', 'qwen3-32b'))
        self.assertEqual(first['chat_template_kwargs'], {'enable_thinking': False})
        self.assertIs(first['think'], False)                                   # escapebaek/localapi 게이트웨이 방식
        self.assertNotIn('response_format', posts[1][2])                      # 400 이면 옵션 빼고 다시

    def test_not_configured_without_url_or_key(self):
        from django.test import override_settings
        from . import ai_client
        with override_settings(SCHEDULE_AI_PROVIDERS='localai', LOCALAI_URL='', LOCALAI_API_KEY='k'):
            self.assertEqual(ai_client.configured_providers(), [])
        with override_settings(SCHEDULE_AI_PROVIDERS='localai', LOCALAI_URL='https://x/v1', LOCALAI_API_KEY=''):
            self.assertEqual(ai_client.configured_providers(), [])

    def test_schedule_ai_uses_gemini_and_hides_local_ai(self):
        # 수술 스케줄 분석은 이제 Gemini 만 사용. 로컬 AI 는 키가 있어도 쓰지 않음 (코드만 남김)
        from django.conf import settings
        from django.test import override_settings
        from . import ai_client
        self.assertEqual(settings.SCHEDULE_AI_PROVIDERS, 'gemini')
        self.assertEqual((settings.GROQ_API_KEY, settings.OPENROUTER_API_KEY), ('', ''))
        with override_settings(GEMINI_API_KEY='k', LOCALAI_URL='https://x/v1', LOCALAI_API_KEY='k'):
            self.assertEqual(ai_client.configured_providers(), ['gemini'])
        with override_settings(GEMINI_API_KEY=''):
            self.assertEqual(ai_client.configured_providers(), [])


class GeminiScheduleTests(TestCase):
    """수술 스케줄 AI = Gemini 무료 모델. 한도가 다 차면 '지금은 사용할 수 없음' 안내."""

    def resp(self, code, body):
        from unittest import mock
        r = mock.Mock(status_code=code, text=json.dumps(body))
        r.json.return_value = body
        return r

    def quota(self, quota_id):
        return self.resp(429, {"error": {"code": 429, "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
             "violations": [{"quotaId": quota_id}]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "20s"}]}})

    def test_model_order_starts_with_schedule_models(self):
        from django.test import override_settings
        from . import gemini_client
        with override_settings(SCHEDULE_GEMINI_MODELS='a,b', GEMINI_MODEL='b', GEMINI_FALLBACK_MODELS='c,a'):
            self.assertEqual(gemini_client.model_chain(), ['a', 'b', 'c'])

    def test_daily_quota_says_unavailable_with_reset_time(self):
        from unittest import mock
        from django.test import override_settings
        from . import ai_client, gemini_client
        with override_settings(GEMINI_API_KEY='k', SCHEDULE_GEMINI_MODELS='m1,m2', GEMINI_MODEL='m1',
                               GEMINI_FALLBACK_MODELS=''), \
                mock.patch.object(gemini_client.requests, 'post',
                                  return_value=self.quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier")) as post:
            with self.assertRaises(gemini_client.ScheduleExtractionError) as ctx:
                ai_client.extract_schedules("메모 형식 일정", "memo.txt")
        message = str(ctx.exception)
        self.assertEqual(post.call_count, 2)
        self.assertIn("AI 분석을 사용할 수 없어요", message)
        self.assertIn("한국 시각", message)
        self.assertIn("엑셀·CSV", message)
        self.assertNotIn("LOCALAI", message)

    def test_minute_quota_says_try_again_shortly(self):
        from unittest import mock
        from django.test import override_settings
        from . import gemini_client
        with override_settings(GEMINI_API_KEY='k', SCHEDULE_GEMINI_MODELS='m1', GEMINI_MODEL='m1',
                               GEMINI_FALLBACK_MODELS=''), \
                mock.patch.object(gemini_client.requests, 'post',
                                  return_value=self.quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier")):
            with self.assertRaises(gemini_client.ScheduleExtractionError) as ctx:
                gemini_client.extract_schedules_from_text("메모", "memo.txt")
        self.assertIn("1분쯤 뒤", str(ctx.exception))

    def test_falls_back_to_next_model_on_quota(self):
        from unittest import mock
        from django.test import override_settings
        from . import gemini_client
        ok = self.resp(200, {"candidates": [{"content": {"parts": [{"text": json.dumps({"schedules": [
            {"date": "2026-11-21", "room": "1", "time_slot": "08:00", "surgery_name": "TKA"}]})}]}}]})
        with override_settings(GEMINI_API_KEY='k', SCHEDULE_GEMINI_MODELS='m1,m2', GEMINI_MODEL='m1',
                               GEMINI_FALLBACK_MODELS=''), \
                mock.patch.object(gemini_client.requests, 'post',
                                  side_effect=[self.quota("PerDay"), ok]) as post:
            records = gemini_client.extract_schedules_from_text("메모", "memo.txt")
        self.assertEqual(records[0]["surgery_name"], "TKA")
        self.assertIn("/m2:", post.call_args.args[0])

    def test_no_key_message_does_not_mention_local_ai(self):
        from django.test import override_settings
        from . import ai_client, gemini_client
        with override_settings(GEMINI_API_KEY=''):
            with self.assertRaises(gemini_client.ScheduleExtractionError) as ctx:
                ai_client.extract_schedules("메모", "memo.txt")
        self.assertNotIn("LOCAL", str(ctx.exception))
        self.assertIn("GEMINI_API_KEY", str(ctx.exception))

    def test_ai_check_shows_gemini_when_local_ai_hidden(self):
        from unittest import mock
        from django.contrib.auth import get_user_model
        from django.test import override_settings
        from django.urls import reverse
        from . import ai_client
        admin = get_user_model().objects.create_user(username='adm', password='pw', is_staff=True)
        self.client.force_login(admin)
        ok = self.resp(200, {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]})
        with override_settings(GEMINI_API_KEY='k', SCHEDULE_GEMINI_MODELS='m1'), \
                mock.patch.object(ai_client.requests, 'post', return_value=ok):
            data = self.client.get(reverse('schedule_ai_check')).json()
        self.assertIn("정상", data["결론"])
        self.assertNotIn("LOCALAI_URL", data)


class LocalAiDiagnosticsTests(TestCase):
    """로컬 AI 에 못 닿을 때 원인을 화면 문구로, 관리자용 점검 주소로 알려줌."""

    def setUp(self):
        from . import ai_client
        ai_client._discovered_models.clear()
        ai_client._discovery_errors.clear()
        self.addCleanup(ai_client._discovered_models.clear)
        self.addCleanup(ai_client._discovery_errors.clear)

    def local(self, **extra):
        from django.test import override_settings
        conf = dict(SCHEDULE_AI_PROVIDERS='localai', LOCALAI_URL='https://ai.example.ts.net',
                    LOCALAI_API_KEY='k', LOCALAI_MODEL='', SCHEDULE_AI_TIME_BUDGET=100)
        conf.update(extra)
        return override_settings(**conf)

    def resp(self, code, body):
        from unittest import mock
        r = mock.Mock(status_code=code, text=json.dumps(body))
        r.json.return_value = body
        return r

    def test_dns_failure_explains_tailscale_funnel(self):
        from unittest import mock
        from . import ai_client
        err = ai_client.requests.ConnectionError("Failed to resolve 'ai.example.ts.net' ([Errno -2] Name or service not known)")
        with self.local(), mock.patch.object(ai_client.requests, 'get', side_effect=err):
            with self.assertRaises(ai_client.ScheduleExtractionError) as ctx:
                ai_client.extract_schedules('메모', 'm.txt')
        self.assertIn('ai.example.ts.net 주소를 인터넷에서 찾을 수 없습니다', str(ctx.exception))
        self.assertIn('Tailscale Funnel', str(ctx.exception))

    def test_key_rejected_and_ollama_list_fallback(self):
        from unittest import mock
        from . import ai_client
        with self.local(), mock.patch.object(ai_client.requests, 'get', return_value=self.resp(401, {})):
            self.assertIn('ai.example.ts.net 가 API 키를 거부했습니다 (401)', ai_client.list_models('localai')[1])
        calls = []

        def fake_get(url, **kw):
            calls.append(url)
            return self.resp(404, {}) if url.endswith('/v1/models') else self.resp(200, {'models': [{'name': 'qwen3:32b'}]})

        with self.local(), mock.patch.object(ai_client.requests, 'get', side_effect=fake_get):
            self.assertEqual(ai_client.list_models('localai'), (['qwen3:32b'], ''))
        self.assertEqual(calls, ['https://ai.example.ts.net/v1/models', 'https://ai.example.ts.net/api/tags'])

    def test_empty_502_means_gateway_is_off(self):
        from unittest import mock
        from . import ai_client
        empty = mock.Mock(status_code=502, text='')
        with self.local(), mock.patch.object(ai_client.requests, 'get', return_value=empty):
            reason = ai_client.list_models('localai')[1]
        self.assertIn('게이트웨이 프로그램이 꺼져 있습니다 (502)', reason)
        self.assertIn('start_windows.bat', reason)

    def test_key_is_sent_in_common_headers_and_cleaned(self):
        from . import ai_client
        with self.local(LOCALAI_API_KEY='secret'):
            h = ai_client._headers('localai')
        self.assertEqual((h['Authorization'], h['X-API-Key'], h['api-key']), ('Bearer secret', 'secret', 'secret'))
        with self.local(LOCALAI_API_KEY='secret', LOCALAI_AUTH_HEADER='X-Token'):
            h = ai_client._headers('localai')
        self.assertEqual(h.get('X-Token'), 'secret')
        self.assertNotIn('Authorization', h)
        with self.local(GROQ_API_KEY='g'):
            self.assertNotIn('X-API-Key', ai_client._headers('groq'))    # 다른 제공자에는 보내지 않음

    def test_ai_check_page(self):
        from unittest import mock
        from . import ai_client
        User = get_user_model()
        member = User.objects.create_user('m', password='x')
        staff = User.objects.create_user('s', password='x', is_staff=True)
        url = reverse('schedule_ai_check')
        self.client.force_login(member)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(staff)
        chat = self.resp(200, {'choices': [{'message': {'content': '{"ok": true}'}}]})
        with self.local(), mock.patch.object(ai_client.requests, 'get', return_value=self.resp(200, {'data': [{'id': 'qwen'}]})), \
                mock.patch.object(ai_client.requests, 'post', return_value=chat):
            data = self.client.get(url).json()
        self.assertEqual(data['1. 모델 목록'], ['qwen'])
        self.assertTrue(data['결론'].startswith('정상'))
        self.assertTrue(data['LOCALAI_API_KEY'].startswith('설정됨 (길이 1, sha256 앞자리 '))   # 키 값은 보여주지 않음
        err = ai_client.requests.ConnectionError('Connection refused')
        with self.local(), mock.patch.object(ai_client.requests, 'get', side_effect=err):
            data = self.client.get(url).json()
        self.assertIn('연결을 거부했습니다', data['결론'])


class LocalAiChunkTests(TestCase):
    """로컬 AI: 긴 파일은 조각내 차례로 요청하고 결과를 합침 (한 번에 긴 JSON 을 만들면 시간 초과)."""

    def test_split_chunks_table_and_memo(self):
        from .ai_client import split_chunks
        table = "\n".join(["날짜\t방\t환자"] + [f"9/30\t{i}\t환자{i}" for i in range(7)])
        chunks = split_chunks(table, 3)
        self.assertEqual(len(chunks), 3)
        self.assertTrue(all(c.startswith("날짜\t방\t환자\n") for c in chunks))   # 머리글은 조각마다
        self.assertEqual(sum(c.count("환자") - 1 for c in chunks), 7)              # 행은 빠짐없이 한 번씩
        self.assertEqual(split_chunks(table, 10), [table])                          # 짧으면 그대로
        memo = "9월 30일 수술\n" + "\n\n".join(f"{i}번방\n홍길동{i}\nLap chole" for i in range(4))
        for chunk in split_chunks(memo, 4)[:-1]:
            self.assertTrue(chunk.rstrip().endswith("Lap chole"))                   # 기록 중간에서 안 끊김

    def test_chunks_are_requested_in_order_merged_and_deduped(self):
        from unittest import mock
        from django.test import override_settings
        from . import ai_client
        text = "\n".join(["방 환자"] + [f"10{i} 환자{i}" for i in range(4)])
        header_rec = rec('100', '08:00', '머리글', 'Op')

        def fake_request(name, chunk, note, deadline, allow_empty=False):
            self.assertTrue(allow_empty)
            rows = [line for line in chunk.splitlines()[1:]]
            return [header_rec] + [rec(r.split()[0], '09:00', r.split()[1], 'Op') for r in rows]

        seen = []
        with override_settings(SCHEDULE_AI_PROVIDERS='localai', LOCALAI_URL='https://x', LOCALAI_API_KEY='k',
                               LOCALAI_CHUNK_LINES=2, LOCALAI_SCHEDULE_BUDGET=100), \
                mock.patch.object(ai_client, '_request_schedules', side_effect=fake_request) as req:
            result = ai_client.extract_schedules(text, 'm.txt', lambda i, n: seen.append((i, n)))
        self.assertEqual(req.call_count, 2)
        self.assertEqual(seen, [(0, 2), (1, 2)])
        self.assertEqual([r['patient_name'] for r in result], ['머리글', '환자0', '환자1', '환자2', '환자3'])

    def test_job_status_reports_progress(self):
        from .models import ScheduleUploadJob
        from .views import PROGRESS_MARK
        user = get_user_model().objects.create_user('doc', password='x')
        user.is_specially_approved = True
        user.save()
        self.client.force_login(user)
        job = ScheduleUploadJob.objects.create(user=user, filename='m.txt', message='열 이름 없음' + PROGRESS_MARK + '3조각 중 2번째 분석 중')
        data = self.client.get(reverse('schedule_upload_job', args=[job.id])).json()['job']
        self.assertEqual((data['message'], data['progress']), ('열 이름 없음', '3조각 중 2번째 분석 중'))
        page = self.client.get(reverse('schedule_dashboard'), {'job': job.id})
        self.assertContains(page, '<b id="jobProgress">3조각 중 2번째 분석 중</b>', html=True)


class TableFormatVariantTests(TestCase):
    """병원마다 열 순서·이름이 달라도 표로 같은 결과 (가짜 데이터)."""
    HEADER = ["입실시간", "수술실", "시간", "수술명", "환자명", "등록번호", "나이", "성별", "예정소요시간", "수술종료시간"]
    ROWS = [["", "2구역1번방", "8A", "Lap chole", "홍길동", "11112222", "60세", "M", "90", ""],
            ["", "2구역2번방", "TF1", "TKR", "김철수", "33334444", "70세", "F", "1:30", ""]]

    def parse(self, header, rows):
        from .table_parser import parse_table_rows
        return parse_table_rows([header] + rows)

    def expect(self, recs):
        self.assertEqual([(r["time_slot"], r["duration"], r["patient_info"]) for r in recs],
                         [("8A", 90, "11112222 (M/60세)"), ("TF1", 90, "33334444 (F/70세)")])

    def test_original_and_shuffled_columns_match(self):
        self.expect(self.parse(self.HEADER, self.ROWS))
        order = [8, 3, 0, 7, 5, 1, 9, 6, 4, 2]      # 비어 있는 '입실시간' 이 '시간' 보다 앞에 와도
        self.expect(self.parse([self.HEADER[i] for i in order], [[r[i] for i in order] for r in self.ROWS]))

    def test_ambiguous_names_are_resolved_by_values(self):
        # '수술시간' 이 시작 시각(8A)을 담은 병원 + 'Expected Time' 영어 이름
        header = ["입실시간", "수술실", "수술시간", "수술명", "환자명", "등록번호", "나이", "성별", "예상소요시간", "수술종료시간"]
        self.expect(self.parse(header, self.ROWS))
        header = ["Actual In", "OR", "Start", "Operation", "Name", "Chart No", "나이", "성별", "Expected Time", "End"]
        self.expect(self.parse(header, self.ROWS))

    def durations(self, values):
        header = ["수술실", "시간", "수술명", "환자명", "예상시간"]
        rows = [[f"{i + 1}번방", "08:00", "Op", f"환자{i}", v] for i, v in enumerate(values)]
        return [r["duration"] for r in self.parse(header, rows)]

    def test_hhmm_duration_column(self):
        # 0500 = 5시간 (500분 아님): 앞자리 0 이 있으면 시·분
        self.assertEqual(self.durations(["0500", "0130", "0045"]), [300, 90, 45])
        # 앞자리 0 없이 숫자로 와도 15분 단위로 떨어지는 쪽 (130/200/500 -> 90/120/300)
        self.assertEqual(self.durations([130, 200, 500]), [90, 120, 300])

    def test_minute_duration_column_stays_minutes(self):
        self.assertEqual(self.durations([120, 150, 240, 30]), [120, 150, 240, 30])
        self.assertEqual(self.durations(["90", "180", "300"]), [90, 180, 300])  # 90·180 은 시·분일 수 없음
        self.assertEqual(self.durations([300, 600]), [300, 600])                # 애매하면 분
        self.assertEqual(self.durations(["1:30", "0200", "45분"]), [90, 120, 45])

    def test_workbook_zero_padded_number_format(self):
        import openpyxl
        from .table_parser import parse_workbook
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["수술실", "시간", "수술명", "환자명", "예상시간"])
        for i, minutes in enumerate([500, 300]):  # 숫자 500 이 '0000' 서식으로 0500 처럼 보이는 셀
            ws.append([f"{i + 1}번방", "08:00", "Op", f"환자{i}", minutes])
            ws.cell(row=i + 2, column=5).number_format = "0000"
        self.assertEqual([r["duration"] for r in parse_workbook(wb)], [300, 180])


class UploadJobTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)

    def upload(self, **ai):
        from unittest import mock
        from django.core.files.uploadedfile import SimpleUploadedFile
        with mock.patch('schedule.views.extract_schedules', **ai), \
                mock.patch('schedule.views.start_background', side_effect=lambda f, *a: f(*a)):
            return self.client.post(reverse('schedule_dashboard'),
                                     {'file': SimpleUploadedFile('memo.txt', '자유 형식'.encode()), 'action': 'update'})

    def test_ai_upload_runs_as_job(self):
        from .models import ScheduleUploadJob
        res = self.upload(return_value=[rec('101', '08:00', '홍길동', 'Op')])
        job = ScheduleUploadJob.objects.get(user=self.user)
        self.assertRedirects(res, f"{reverse('schedule_dashboard')}?job={job.id}", fetch_redirect_response=False)
        status = self.client.get(reverse('schedule_upload_job', args=[job.id])).json()['job']
        self.assertEqual(status['state'], 'done')
        self.assertEqual(SurgerySchedule.objects.get(user=self.user).patient_name, '홍길동')
        page = self.client.get(f"{reverse('schedule_dashboard')}?job={job.id}")
        self.assertContains(page, '1건을 AI로 읽어 반영했습니다')

    def test_ai_failure_reported_not_500(self):
        from .gemini_client import ScheduleExtractionError
        from .models import ScheduleUploadJob
        self.upload(side_effect=ScheduleExtractionError('모두 혼잡'))
        job = ScheduleUploadJob.objects.get(user=self.user)
        self.assertEqual((job.status, job.message), ('error', '모두 혼잡'))

    def test_unexpected_error_becomes_job_error(self):
        from .models import ScheduleUploadJob
        self.upload(side_effect=RuntimeError('boom'))
        self.assertEqual(ScheduleUploadJob.objects.get(user=self.user).status, 'error')

    def test_stale_running_job_marked_failed(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import ScheduleUploadJob
        job = ScheduleUploadJob.objects.create(user=self.user, filename='x')
        ScheduleUploadJob.objects.filter(id=job.id).update(updated_at=timezone.now() - timedelta(minutes=30))
        self.assertEqual(self.client.get(reverse('schedule_upload_job', args=[job.id])).json()['job']['state'], 'error')

    def test_cannot_see_other_users_job(self):
        from .models import ScheduleUploadJob
        other = get_user_model().objects.create_user('other', password='x')
        job = ScheduleUploadJob.objects.create(user=other, filename='x')
        self.assertEqual(self.client.get(reverse('schedule_upload_job', args=[job.id])).status_code, 404)


class AnesthesiaTypeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)

    def test_normalize(self):
        from .table_parser import normalize_anesthesia as n
        self.assertEqual([n(v) for v in ['전신', 'General (ETT)', 'TIVA', 'S/A', '척추마취', 'Epidural', 'CSE',
                                          'nerve block', 'MAC/sedation', '국소', 'Spinal + sedation', '']],
                         ['GA', 'GA', 'GA', 'SA', 'SA', 'EA', 'CSE', 'BL', 'MAC', 'LA', 'SA', ''])
        self.assertEqual(n('gamma knife'), 'gamma knife')  # 모르는 값은 원문 유지
        self.assertEqual(n('김마취', keep_unknown=False), '')

    def test_table_columns(self):
        from .table_parser import parse_delimited_text
        # '마취방법' 열 + '마취' 열(이름) / '마취' 열(방법)
        a = parse_delimited_text('방,수술명,환자명,마취방법,마취\n101,Op,A,척추,이마취\n')[0]
        self.assertEqual((a['anesthesia_type'], a['anesthesiologist']), ('SA', '이마취'))
        b = parse_delimited_text('방,수술명,환자명,마취의,마취\n101,Op,B,이마취,MAC\n')[0]
        self.assertEqual((b['anesthesia_type'], b['anesthesiologist']), ('MAC', '이마취'))

    def test_board_counts_manual_set_and_kept_on_update(self):
        case = make(self.user, '101', '08:00', name='홍길동', info='')
        make(self.user, '102', '08:00', name='김영희', info='', anesthesia_type='GA')
        res = self.client.post(reverse('schedule_update', args=[case.id]), json.dumps({'anesthesia_type': '척추'}),
                               content_type='application/json')
        self.assertEqual(res.json()['room']['cases'][0]['anesthesia_type'], 'SA')
        board = self.client.get(reverse('schedule_dashboard')).context['board']
        self.assertEqual(board['anesthesia_counts'], {'SA': 1, 'GA': 1})
        # 파일에 마취 방법이 없으면 수동 값 유지, 있으면 파일 값
        update_schedules_from_records([rec('105', '09:00', '홍길동', 'Op'), rec('102', '08:00', '김영희', 'Op', anesthesia_type='MAC/sedation')],
                                      self.user, list(SurgerySchedule.objects.filter(user=self.user)))
        self.assertEqual(dict(SurgerySchedule.objects.filter(user=self.user).values_list('patient_name', 'anesthesia_type')),
                         {'홍길동': 'SA', '김영희': 'MAC'})


class NoticeTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)

    def test_save_and_render(self):
        from .models import BoardNotice
        res = self.client.post(reverse('schedule_notice'), json.dumps({'content': '11시 회의 <b>'}), content_type='application/json')
        self.assertEqual(res.json()['status'], 'success')
        self.client.post(reverse('schedule_notice'), json.dumps({'content': '11시 회의 <b>!'}), content_type='application/json')
        self.assertEqual(BoardNotice.objects.get(user=self.user).content, '11시 회의 <b>!')
        page = self.client.get(reverse('schedule_dashboard'))
        self.assertContains(page, '11시 회의 &lt;b&gt;!')

    def test_notice_is_per_user(self):
        from .models import BoardNotice
        other = get_user_model().objects.create_user('other', password='x')
        BoardNotice.objects.create(user=other, content='비밀 공지')
        self.assertNotContains(self.client.get(reverse('schedule_dashboard')), '비밀 공지')


class HeaderVariantTests(TestCase):
    """다른 병원·EMR 양식의 열 이름도 표로 읽히는지 (열 이름이 조금씩 달라도)."""

    HEADERS = {
        'kr_basic': ["날짜", "방", "시간", "수술명", "진료과", "집도의", "수술 시간", "환자명", "환자정보", "진행 상황"],
        'kr_formal': ["수술일자", "수술실", "순번", "예정시각", "진료과", "집도의사", "마취의사", "마취방법", "환자성명", "등록번호", "성별", "나이", "수술명", "진행상태"],
        'en_emr': ["Date", "OR", "Start Time", "Est. Duration", "Dept", "Surgeon", "Anesthesiologist", "Anesthesia", "Patient Name", "MRN", "Sex/Age", "Procedure", "Status"],
        'en_abbr': ["OP Date", "Room No.", "Seq", "Time", "Department", "Operator", "Anes. Dr", "Anes. Type", "Name", "Chart No", "Age/Sex", "Operation Name", "Progress"],
        'kr_units': ["수술방번호", "수술시작예정", "소요시간(분)", "과명", "주집도의", "담당마취의", "마취종류", "환자명", "병록번호", "성별/나이", "수술명(국문)", "수술상태"],
        'kr_short': ["방번호", "시작", "예상시간", "과", "집도", "마취", "성명", "ID", "S/A", "수술", "상태"],
        'us': ["OR Room", "Scheduled Start", "Procedure Description", "Primary Surgeon", "Anesthesia Provider", "Anesthesia Type", "Patient", "MRN", "Case Status"],
        'ward_col': ["수술일", "수술실", "병실", "시간", "환자명", "등록번호", "진단명", "수술명", "집도의", "상태"],
        'en_short': ["Room#", "Time", "Case", "Surgeon", "Anesth", "Pt", "Age", "Sex", "Status"],
        'kr_spaced': ["수술실(호)", "예정 시간", "수술 명", "집도 의", "환자 이름", "환자 번호", "마취 방법", "진행"],
    }

    def parse(self, header, row):
        from .table_parser import parse_table_rows
        report = {}
        return parse_table_rows([header, row], report=report), report

    def test_all_variants_read_as_tables(self):
        for name, header in self.HEADERS.items():
            with self.subTest(name):
                row = [f"v{i}" for i in range(len(header))]
                records, report = self.parse(header, row)
                self.assertIsNotNone(records, report.get('reason'))
                rec = records[0]
                # 방·수술명·환자 정보가 빠짐없이 들어와야 함
                self.assertTrue(rec['room'] and rec['surgery_name'])
                self.assertTrue(rec['patient_name'] or rec['patient_info'])

    def test_field_mapping_details(self):
        h = self.HEADERS['kr_formal']
        row = ['2026-09-25', '3', '1', '08:30', 'OS', '김집도', '이마취', '척추', '홍길동', '12345678', 'M', '70', 'TKRA', '대기']
        rec = self.parse(h, row)[0][0]
        self.assertEqual(
            {k: rec[k] for k in ('date', 'room', 'time_slot', 'surgeon', 'anesthesiologist', 'anesthesia_type', 'patient_name', 'patient_info', 'surgery_name', 'status')},
            {'date': '2026-09-25', 'room': '3', 'time_slot': '08:30', 'surgeon': '김집도', 'anesthesiologist': '이마취', 'anesthesia_type': 'SA',
             'patient_name': '홍길동', 'patient_info': '12345678 (M/70)', 'surgery_name': 'TKRA', 'status': '예정'})

    def test_ward_room_and_diagnosis_are_not_misread(self):
        h = self.HEADERS['ward_col']
        rec, report = self.parse(h, ['2026-09-25', '5', '702호', '08:00', '홍길동', '123', '무릎 관절염', 'TKRA', '김', '대기'])
        self.assertEqual((rec[0]['room'], rec[0]['surgery_name']), ('5', 'TKRA'))
        self.assertEqual(report['unused'], ['병실', '진단명'])

    def test_unsure_tables_go_to_ai(self):
        # 수술명 열 없음 / 환자 열을 못 찾았는데 모르는 열이 있음 -> 표로 읽지 않음(AI 로)
        for header in (["방", "시간", "환자명", "집도의"], ["방", "시간", "수술명", "Pt. Nm"]):
            with self.subTest(header):
                records, report = self.parse(header, ["101", "08:00", "x", "y"])
                self.assertIsNone(records)
                self.assertTrue(report['reason'])

    def test_two_row_header_and_section_rows(self):
        from .table_parser import parse_table_rows
        rec = parse_table_rows([["수술", "", "환자", "", ""], ["방", "수술명", "이름", "번호", "집도의"],
                                ["101", "TKRA", "홍길동", "123456", "김"]])[0]
        self.assertEqual((rec['patient_name'], rec['patient_info']), ('홍길동', '123456'))
        recs = parse_table_rows([["방", "시간", "수술명", "환자명"], ["2026-09-25"], ["3번방"], ["", "08:00", "Op1", "A"],
                                 ["OR 5"], ["", "09:00", "Op2", "B"]])
        self.assertEqual([(r['date'], r['room']) for r in recs], [('2026-09-25', '3번방'), ('2026-09-25', 'OR 5')])

    def test_upload_message_lists_columns_and_table_always_wins(self):
        from unittest import mock
        from django.core.files.uploadedfile import SimpleUploadedFile
        user = get_user_model().objects.create_user('doc', password='x')
        user.is_specially_approved = True
        user.save()
        self.client.force_login(user)
        csv_bytes = '수술실,예정시각,수술명,집도의사,환자성명,병실\n3,08:00,TKRA,김,홍길동,702\n'.encode()
        res = self.client.post(reverse('schedule_dashboard'), {'file': SimpleUploadedFile('s.csv', csv_bytes)}, follow=True)
        msg = [str(m) for m in res.context['messages']][0]
        self.assertIn('1건을 표 형식으로', msg)
        self.assertIn('환자성명→환자명', msg)
        self.assertIn('사용하지 않은 열: 병실', msg)
        # 'AI로 분석' 선택지는 없앰: 예전 화면이 force_ai 를 보내도 표로 읽을 수 있으면 AI 를 부르지 않음
        with mock.patch('schedule.views.extract_schedules') as ai:
            self.client.post(reverse('schedule_dashboard'), {'file': SimpleUploadedFile('s.csv', csv_bytes), 'force_ai': '1'})
        ai.assert_not_called()
        self.assertNotContains(self.client.get(reverse('schedule_dashboard')), 'force_ai')


class ManualRoomOrderTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)
        self.a = make(self.user, '101', '08:00', status='진행중', name='A', info='')
        self.b = make(self.user, '101', '10:00', status='예정', name='B', info='')
        self.c = make(self.user, '101', '12:00', status='예정', name='C', info='')

    def post(self, case, payload):
        res = self.client.post(reverse('schedule_update', args=[case.id]), json.dumps(payload), content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def order(self, room='101'):
        board = self.client.get(reverse('schedule_dashboard')).context['board']
        found = next((r for r in board['rooms'] if r['room'] == room), None)
        return [c['patient_name'] for c in found['cases']] if found else []

    def test_move_up_and_down(self):
        room = self.post(self.c, {'move': 'up'})['room']
        self.assertEqual([c['patient_name'] for c in room['cases']], ['A', 'C', 'B'])
        self.post(self.a, {'move': 'down'})
        self.assertEqual(self.order(), ['C', 'A', 'B'])
        self.post(self.c, {'move': 'up'})  # 이미 맨 앞 - 그대로
        self.assertEqual(self.order(), ['C', 'A', 'B'])

    def test_reorder_changes_which_case_starts_next(self):
        self.post(self.c, {'move': 'up'})           # A, C, B
        self.post(self.a, {'status': 'finished'})   # 다음 = C
        statuses = dict(SurgerySchedule.objects.filter(user=self.user).values_list('patient_name', 'status'))
        self.assertEqual(statuses, {'A': '완료', 'C': '진행중', 'B': '예정'})

    def test_move_to_other_room_returns_board(self):
        data = self.post(self.b, {'room': ' 205 '})
        self.assertEqual(data['room']['room'], '205')
        self.assertEqual([r['room'] for r in data['board']['rooms']], ['101', '205'])
        self.assertEqual(self.order('101'), ['A', 'C'])
        self.assertEqual(self.order('205'), ['B'])

    def test_schedule_update_resets_manual_room_and_order_to_file(self):
        self.post(self.b, {'room': '205'})
        self.post(self.c, {'move': 'up'})           # B 는 205 로, 101: C 를 A 앞으로
        self.assertEqual(self.order('101'), ['C', 'A'])
        # 업데이트 파일: B 는 101 그대로, C 는 301 로 바뀜 -> 파일이 기준
        records = [rec('101', '08:00', 'A', 'Op'), rec('101', '10:00', 'B', 'Op'), rec('301', '09:00', 'C', 'Op'),
                   rec('101', '13:00', 'D', 'Op')]
        update_schedules_from_records(records, self.user, list(SurgerySchedule.objects.filter(user=self.user)))
        self.assertEqual(self.order('101'), ['A', 'B', 'D'])
        self.assertEqual(self.order('301'), ['C'])
        self.assertEqual(self.order('205'), [])
        self.assertFalse(SurgerySchedule.objects.filter(user=self.user).exclude(position=0).exists())
        # 메모 등 수술별 정보는 그대로 같은 수술에 남음 (같은 행이 갱신됨)
        self.assertEqual(SurgerySchedule.objects.get(user=self.user, patient_name='B').id, self.b.id)

    def test_invalid_room_or_move_rejected(self):
        for payload in ({'room': '  '}, {'move': 'sideways'}):
            res = self.client.post(reverse('schedule_update', args=[self.a.id]), json.dumps(payload), content_type='application/json')
            self.assertEqual(res.status_code, 400)


class ExpectedEndTests(TestCase):
    """진행 중 수술의 종료 예정 = 진행중으로 바꾼 시각 + 예상 시간."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)
        self.a = make(self.user, '101', '08:00', name='A', duration=120)
        self.b = make(self.user, '101', '10:00', name='B', duration=90)

    def post(self, case, **data):
        return self.client.post(reverse('schedule_update', args=[case.id]), json.dumps(data), content_type='application/json')

    def get(self, case):
        return SurgerySchedule.objects.get(id=case.id)

    def test_start_finish_and_auto_start_record_times(self):
        from datetime import datetime, timezone as dt_tz
        t1 = datetime(2026, 8, 27, 0, 5, tzinfo=dt_tz.utc)     # 09:05 KST
        with _mock.patch('schedule.views._now', return_value=t1):
            room = self.post(self.a, status='ongoing').json()['room']
        self.assertEqual(self.get(self.a).started_at, t1)
        self.assertEqual(room['cases'][0]['started_at'], '2026-08-27T09:05:00+09:00')
        t2 = datetime(2026, 8, 27, 2, 0, tzinfo=dt_tz.utc)
        with _mock.patch('schedule.views._now', return_value=t2):
            self.post(self.a, status='finished')
        a, b = self.get(self.a), self.get(self.b)
        self.assertEqual((a.started_at, a.finished_at), (t1, t2))
        self.assertEqual((b.status, b.started_at), ('진행중', t2))    # 다음 수술 자동 시작 시각
        self.post(self.b, status='pending')
        self.assertIsNone(self.get(self.b).started_at)

    def test_restarting_other_case_clears_previous_start(self):
        self.post(self.a, status='ongoing')
        self.post(self.b, status='ongoing')
        self.assertIsNone(self.get(self.a).started_at)
        self.assertIsNotNone(self.get(self.b).started_at)

    def test_edit_duration_and_start_time(self):
        from datetime import datetime, timezone as dt_tz
        self.post(self.a, status='ongoing')
        now = datetime(2026, 8, 27, 1, 0, tzinfo=dt_tz.utc)    # 10:00 KST
        with _mock.patch('schedule.views._now', return_value=now):
            res = self.post(self.a, duration=150, started_at='08:40')
        self.assertEqual(res.status_code, 200)
        a = self.get(self.a)
        self.assertEqual((a.duration, a.started_at), (150, datetime(2026, 8, 26, 23, 40, tzinfo=dt_tz.utc)))
        # 지금보다 늦은 시각 -> 자정 전에 시작한 수술 (전날)
        with _mock.patch('schedule.views._now', return_value=now):
            self.post(self.a, started_at='23:30')
        self.assertEqual(self.get(self.a).started_at, datetime(2026, 8, 26, 14, 30, tzinfo=dt_tz.utc))
        for bad in ({'duration': -5}, {'duration': 5000}, {'duration': 'abc'}, {'started_at': '25:00'}, {'started_at': '9시'}):
            with self.subTest(bad):
                self.assertEqual(self.post(self.a, **bad).status_code, 400)
        self.assertEqual(self.get(self.a).duration, 150)

    def test_update_keeps_start_time_and_manual_duration(self):
        self.post(self.a, status='ongoing')
        self.post(self.b, duration=45)
        started = self.get(self.a).started_at
        records = [rec('101', '08:00', 'A', 'Op', '12345678 (M/40)', duration=100),
                   rec('101', '10:00', 'B', 'Op', '12345678 (M/40)', duration=0)]
        update_schedules_from_records(records, self.user, list(SurgerySchedule.objects.filter(user=self.user)))
        a, b = self.get(self.a), self.get(self.b)
        self.assertEqual((a.started_at, a.duration), (started, 100))   # 파일에 값이 있으면 파일 기준
        self.assertEqual(b.duration, 45)                                 # 파일이 비었으면 직접 입력한 값 유지

    def test_dashboard_has_eta_hooks(self):
        self.post(self.a, status='ongoing')
        res = self.client.get(reverse('schedule_dashboard'))
        self.assertContains(res, 'id="timeForm"')
        self.assertContains(res, '"started_at": "20')


class DurationColumnTests(TestCase):
    """예상 시간 열: 규칙 → 종료 시각으로 계산 → (그래도 없으면) AI 에 열만 물어봄."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_clock_parsing(self):
        from .table_parser import clock_minutes, duration_from_times
        for text, minutes in [('09:30', 570), ('8A', 480), ('1:30P', 810), ('2 PM', 840), ('오후 2시', 840),
                              ('9시 30분', 570), ('12A', 0), ('3', None), ('MD', None), ('25:00', None)]:
            with self.subTest(text):
                self.assertEqual(clock_minutes(text), minutes)
        self.assertEqual(duration_from_times('23:00', '01:30'), 150)
        self.assertEqual(duration_from_times('MD', '11:00'), 0)

    def test_end_time_column_gives_duration(self):
        from .table_parser import parse_table_rows
        report = {}
        recs = parse_table_rows([['방', '시작시간', '종료예정', '수술명', '환자명'],
                                 ['1', '08:30', '10:00', 'TKRA', 'A'], ['1', '1P', '3:15P', 'THRA', 'B']], report=report)
        self.assertEqual([r['duration'] for r in recs], [90, 135])
        self.assertIn('종료예정→종료시각', report['used'])

    def test_ai_found_column_is_used_and_checked(self):
        from .table_parser import parse_table_rows
        rows = [['방', '시간', '수술명', '환자명', 'OP예정', '비고2'],
                ['1', '08:00', 'TKRA', '홍길동', '90', '김'], ['1', '10:00', 'THRA', '김철수', '2시간', '이']]
        seen = []

        def resolver(candidates):
            seen.extend(candidates)
            return (4, 'duration')
        report = {}
        recs = parse_table_rows(rows, report=report, resolve_duration=resolver)
        self.assertEqual([r['duration'] for r in recs], [90, 120])
        self.assertIn('OP예정→소요시간(AI)', report['used'])
        # AI 에는 모르는 열의 이름과 시간처럼 생긴 값만 (환자 이름 등 글자는 가림)
        self.assertEqual(seen, [{'index': 4, 'header': 'OP예정', 'samples': ['90', '2시간']},
                                {'index': 5, 'header': '비고2', 'samples': ['(글자)', '(글자)']}])
        # 엉뚱한 열을 고르면 값 검증에서 걸러 예상 시간 없음
        recs = parse_table_rows(rows, resolve_duration=lambda c: (5, 'duration'))
        self.assertEqual([r['duration'] for r in recs], [0, 0])
        # AI 오류는 업로드를 막지 않음
        recs = parse_table_rows(rows, resolve_duration=_mock.Mock(side_effect=RuntimeError('down')))
        self.assertEqual(len(recs), 2)

    def test_rule_found_column_skips_ai(self):
        from .table_parser import parse_table_rows
        resolver = _mock.Mock()
        parse_table_rows([['방', '수술명', '환자명', '소요시간'], ['1', 'Op', 'A', '60']], resolve_duration=resolver)
        resolver.assert_not_called()

    @_mock.patch('schedule.ai_client.configured_providers', return_value=['groq'])
    def test_find_duration_column_asks_once_per_layout(self, _providers):
        from .ai_client import find_duration_column
        cands = [{'index': 4, 'header': 'OP예정', 'samples': ['90']}]
        with _mock.patch('schedule.ai_client.ask_json', return_value={'index': 4, 'kind': 'duration'}) as ask:
            self.assertEqual(find_duration_column(cands), (4, 'duration'))
            self.assertEqual(find_duration_column(cands), (4, 'duration'))
        ask.assert_called_once()
        self.assertIn('OP예정', ask.call_args[0][1])
        with _mock.patch('schedule.ai_client.ask_json', return_value={'index': None, 'kind': None}):
            self.assertIsNone(find_duration_column([{'index': 1, 'header': 'X', 'samples': []}]))
        with _mock.patch('schedule.ai_client.ask_json', return_value=None) as ask:   # 실패는 기억하지 않음
            find_duration_column([{'index': 2, 'header': 'Y', 'samples': []}])
            find_duration_column([{'index': 2, 'header': 'Y', 'samples': []}])
        self.assertEqual(ask.call_count, 2)

    def test_no_ai_keys_means_no_call(self):
        from .ai_client import find_duration_column
        with _mock.patch('schedule.ai_client.configured_providers', return_value=[]), \
                _mock.patch('schedule.ai_client.ask_json') as ask:
            self.assertIsNone(find_duration_column([{'index': 1, 'header': 'X', 'samples': []}]))
        ask.assert_not_called()

    def test_upload_uses_ai_column_and_says_so(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from . import ai_client
        user = get_user_model().objects.create_user('doc', password='x')
        user.is_specially_approved = True
        user.save()
        self.client.force_login(user)
        csv_bytes = '방,시간,수술명,환자명,OP예정\n1,08:00,TKRA,홍길동,90\n'.encode()
        with _mock.patch('schedule.views.find_duration_column', wraps=ai_client.find_duration_column), \
                _mock.patch('schedule.ai_client.configured_providers', return_value=['groq']), \
                _mock.patch('schedule.ai_client.ask_json', return_value={'index': 4, 'kind': 'duration'}):
            res = self.client.post(reverse('schedule_dashboard'), {'file': SimpleUploadedFile('s.csv', csv_bytes)}, follow=True)
        self.assertEqual(SurgerySchedule.objects.get(user=user).duration, 90)
        self.assertIn('OP예정→소요시간(AI)', str(list(res.context['messages'])[0]))
        # 예상 시간을 전혀 못 찾으면 직접 입력 안내
        res = self.client.post(reverse('schedule_dashboard'),
                               {'file': SimpleUploadedFile('s.csv', '방,시간,수술명,환자명\n1,08:00,TKRA,홍길동\n'.encode())}, follow=True)
        self.assertIn('수술 메뉴에서 예상 시간을 입력', str(list(res.context['messages'])[0]))


class EditCaseInfoTests(TestCase):
    """현황판에서 예정 시각·수술명 직접 수정."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)
        self.a = make(self.user, '101', '08:00', name='A', info='')
        self.b = make(self.user, '101', '10:00', name='B', info='')

    def post(self, case, **data):
        return self.client.post(reverse('schedule_update', args=[case.id]), json.dumps(data), content_type='application/json')

    def test_edit_time_slot_and_name_reorders_room(self):
        room = self.post(self.a, time_slot='1130', surgery_name='  Lap  chole ').json()['room']
        a = SurgerySchedule.objects.get(id=self.a.id)
        self.assertEqual((a.time_slot, a.surgery_name), ('11:30', 'Lap chole'))
        self.assertEqual([c['id'] for c in room['cases']], [self.b.id, self.a.id])   # 시간 순으로 뒤로

    def test_time_slot_normalization_and_validation(self):
        from schedule.views import normalize_time_slot
        self.assertEqual([normalize_time_slot(v) for v in ('9:30', '930', '9.30', '8A', 'TF1', '')],
                         ['09:30', '09:30', '09:30', '8A', 'TF1', ''])
        self.assertEqual(self.post(self.a, surgery_name='  ').status_code, 400)
        self.assertEqual(SurgerySchedule.objects.get(id=self.a.id).surgery_name, 'Op')
        other = get_user_model().objects.create_user('x', password='x')
        theirs = make(other, '101', '08:00', name='T', info='')
        self.assertEqual(self.post(theirs, surgery_name='hack').status_code, 404)


class RoomKeeperTests(TestCase):
    """근무자 명단 · 방킵 배정."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)
        self.day = '2026-08-27'

    def act(self, **body):
        body.setdefault('date', self.day)
        res = self.client.post(reverse('schedule_staff'), json.dumps(body), content_type='application/json')
        return res

    def state(self, **body):
        res = self.act(**body)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['staff']

    def test_roster_assign_move_unassign_remove(self):
        s = self.state(action='add', names=[' 김철수 ', '이영희', '김철수', ''])
        self.assertEqual([p['name'] for p in s['roster']], ['김철수', '이영희'])        # 공백 정리·중복 제거
        s = self.state(action='assign', name='김철수', room='101')
        s = self.state(action='assign', name='이영희', room='101')                        # 한 방에 여러 명은 가능
        s = self.state(action='assign', name='김철수', room='103')                        # 한 사람은 한 방만: 옮겨짐
        self.assertEqual(s['keepers'], {'101': ['이영희'], '103': ['김철수']})
        self.assertEqual(s['roster'][0]['rooms'], ['103'])
        s = self.state(action='assign', name='김철수', room='101')
        self.assertEqual(s['keepers'], {'101': ['이영희', '김철수']})
        s = self.state(action='unassign', name='이영희', room='101')
        self.assertEqual(s['keepers'], {'101': ['김철수']})
        s = self.state(action='remove', name='김철수')                                     # 명단에서 빼면 배정도 해제
        self.assertEqual((s['keepers'], [p['name'] for p in s['roster']]), ({}, ['이영희']))

    def test_assign_adds_unknown_name_and_bad_requests(self):
        s = self.state(action='assign', name='박새댁', room='105')
        self.assertEqual([p['name'] for p in s['roster']], ['박새댁'])
        self.assertEqual(self.act(action='assign', name='', room='105').status_code, 400)
        self.assertEqual(self.act(action='bogus').status_code, 400)
        self.assertEqual(self.act(date='nope', action='add', names=['a']).status_code, 400)

    def test_days_and_users_are_separate_and_recent_roster(self):
        self.state(action='add', names=['A', 'B'])
        s = self.state(date='2026-08-28', action='add', names=[])
        self.assertEqual((s['roster'], s['recent']), ([], {'date': '2026-08-27', 'count': 2}))
        s = self.state(date='2026-08-28', action='load_recent')
        self.assertEqual([p['name'] for p in s['roster']], ['A', 'B'])
        other = get_user_model().objects.create_user('o', password='x')
        other.is_specially_approved = True
        other.save()
        self.client.force_login(other)
        self.assertEqual(self.state(action='add', names=[])['roster'], [])

    def test_dashboard_shows_keepers_for_board_date(self):
        make(self.user, '101', '08:00')                      # 2026-08-27 일정
        self.state(action='assign', name='김철수', room='101')
        res = self.client.get(reverse('schedule_dashboard'))
        staff = res.context['staff']
        self.assertEqual((staff['date'], staff['keepers']), (self.day, {'101': ['김철수']}))
        self.assertContains(res, 'id="staffBar"')

    def test_mark_off_and_duty(self):
        self.state(action='add', names=['A', 'B'])
        self.state(action='add', role='anes', names=['A'])
        s = self.state(action='mark', name='A', off=True)
        s = self.state(action='mark', name='B', duty='today')
        s = self.state(action='mark', role='anes', name='A', duty='yesterday')
        self.assertEqual(s['marks'], {'keeper': {'A': {'off': True, 'duty': ''}, 'B': {'off': False, 'duty': 'today'}},
                                      'anes': {'A': {'off': False, 'duty': 'yesterday'}}})   # 근무자·마취의 따로
        s = self.state(action='mark', name='A', off=False)
        s = self.state(action='mark', name='B', duty='bogus')                                   # 모르는 값은 해제
        self.assertEqual(s['marks']['keeper'], {})
        self.assertEqual(self.act(action='mark', name='A').status_code, 400)

    def test_saved_roster_fills_new_days_and_remove_is_today_only(self):
        self.state(action='add', names=['A', 'B', 'C'])
        s = self.state(action='save', name='A')
        s = self.state(action='save_all')                                             # B, C 도 고정
        self.assertEqual(s['saved']['keeper'], ['A', 'B', 'C'])
        s = self.state(action='unsave', name='C')                                     # 저장 삭제
        self.assertEqual((s['saved']['keeper'], len(s['roster'])), (['A', 'B'], 3))   # 오늘 명단은 그대로
        # 다음 날: 고정 명단이 자동으로
        s = self.state(date='2026-08-28', action='add', names=[])
        self.assertEqual([p['name'] for p in s['roster']], ['A', 'B'])
        # 오늘만 빼기: 고정은 유지, 그날 다시 들어오지 않음
        s = self.state(date='2026-08-28', action='remove', name='A')
        self.assertEqual(([p['name'] for p in s['roster']], s['saved']['keeper']), (['B'], ['A', 'B']))
        s = self.state(date='2026-08-28', action='add', names=[])
        self.assertEqual([p['name'] for p in s['roster']], ['B'])
        self.assertEqual([p['name'] for p in self.state(date='2026-08-29', action='add', names=[])['roster']], ['A', 'B'])
        # 마취의 고정은 따로, 새 이름을 바로 고정하면 오늘 명단에도 추가
        s = self.state(date='2026-08-29', action='save', role='anes', name='이마취')
        self.assertEqual((s['anes'], s['saved']), (['이마취'], {'keeper': ['A', 'B'], 'anes': ['이마취']}))
        res = self.client.get(reverse('schedule_dashboard'))
        self.assertEqual(res.context['staff']['saved']['keeper'], ['A', 'B'])

    def test_load_recent_from_previous_day_turns_on_call_into_yesterday(self):
        self.state(action='add', names=['A', 'B'])
        self.state(action='mark', name='A', duty='today')
        self.state(action='mark', name='B', off=True)
        s = self.state(date='2026-08-28', action='load_recent')
        self.assertEqual(s['marks']['keeper'], {'A': {'off': False, 'duty': 'yesterday'}})     # 퇴근은 날마다 새로
        self.state(date='2026-08-30', action='load_recent')                                     # 이틀 뒤면 그대로 안 옮김
        self.assertEqual(self.state(date='2026-08-30', action='add', names=[])['marks']['keeper'], {})



class AnesRosterTests(TestCase):
    """마취의 명단 (근무자 명단과 따로)."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)

    def state(self, **body):
        body.setdefault('date', '2026-08-27')
        res = self.client.post(reverse('schedule_staff'), json.dumps(body), content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['staff']

    def test_anes_roster_is_separate_from_keepers(self):
        s = self.state(action='add', role='anes', names=['이마취', '박마취', '이마취'])
        self.assertEqual((s['anes'], s['roster']), (['이마취', '박마취'], []))
        s = self.state(action='add', names=['이마취'])                      # 같은 이름이 근무자에도 있어도 됨
        self.assertEqual([p['name'] for p in s['roster']], ['이마취'])
        s = self.state(action='remove', role='anes', name='박마취')
        self.assertEqual((s['anes'], [p['name'] for p in s['roster']]), (['이마취'], ['이마취']))
        s = self.state(date='2026-08-28', action='add', role='anes', names=[])
        self.assertEqual(s['anes_recent'], {'date': '2026-08-27', 'count': 1})
        s = self.state(date='2026-08-28', action='load_recent', role='anes')
        self.assertEqual((s['anes'], s['roster']), (['이마취'], []))

    def test_table_report_lists_anesthesiologist_as_manual(self):
        from .table_parser import parse_table_rows
        report = {}
        recs = parse_table_rows([['방', '시간', '수술명', '환자명', '마취의'], ['101', '08:00', 'Op', '홍길동', '이마취']], report=report)
        self.assertEqual(len(recs), 1)
        self.assertIn('마취의(현황판에서 직접 입력)', report['unused'])
        self.assertNotIn('마취의', report['used'])


class PlaceCaseTests(TestCase):
    """'순서 변경'에서 끌어다 놓기: 방 안 순서·다른 방으로 이동."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)
        self.a = make(self.user, '101', '08:00', name='A', info='')
        self.b = make(self.user, '101', 'MD', name='B', info='')      # 정형화 안 된 시간 표기
        self.c = make(self.user, '101', '10:00', name='C', info='')
        self.d = make(self.user, '102', '08:00', name='D', info='')

    def place(self, case, room, index):
        res = self.client.post(reverse('schedule_update', args=[case.id]),
                               json.dumps({'place': {'room': room, 'index': index}}), content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        return {r['room']: [c['patient_name'] for c in r['cases']] for r in res.json()['board']['rooms']}

    def test_reorder_within_room_and_move_between_rooms(self):
        board = self.place(self.b, '101', 0)                 # 'MD' 를 맨 앞으로
        self.assertEqual(board['101'], ['B', 'A', 'C'])
        board = self.place(self.a, '101', 2)                 # 맨 뒤로
        self.assertEqual(board['101'], ['B', 'C', 'A'])
        board = self.place(self.c, '102', 0)                 # 다른 방의 맨 앞으로
        self.assertEqual((board['101'], board['102']), (['B', 'A'], ['C', 'D']))
        board = self.place(self.c, '101', 99)                # 범위를 넘으면 맨 뒤
        self.assertEqual((board['101'], board['102']), (['B', 'A', 'C'], ['D']))

    def test_bad_place_and_other_users_case(self):
        bad = lambda body: self.client.post(reverse('schedule_update', args=[self.a.id]), json.dumps(body),
                                            content_type='application/json').status_code
        self.assertEqual(bad({'place': {'room': '', 'index': 0}}), 400)
        self.assertEqual(bad({'place': {'room': '101', 'index': 'x'}}), 400)
        other = get_user_model().objects.create_user('o', password='x')
        theirs = make(other, '101', '08:00', name='Z', info='')
        res = self.client.post(reverse('schedule_update', args=[theirs.id]),
                               json.dumps({'place': {'room': '101', 'index': 0}}), content_type='application/json')
        self.assertEqual(res.status_code, 404)


class OnCallCascadeAndManualCaseTests(TestCase):
    """당직은 그 방 뒤 수술까지 함께 / 수술 직접 추가·삭제."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)

    def post(self, case, **body):
        return self.client.post(reverse('schedule_update', args=[case.id]), json.dumps(body),
                                content_type='application/json')

    def test_on_call_cascades_to_later_unfinished_cases_in_room(self):
        done = make(self.user, '101', '07:00', status='완료', name='A')
        b = make(self.user, '101', '09:00', name='B')
        c = make(self.user, '101', '11:00', name='C')
        later_done = make(self.user, '101', '13:00', status='완료', name='D')
        other = make(self.user, '102', '12:00', name='E')
        res = self.post(b, on_call=True)
        flags = {x['patient_name']: x['on_call'] for x in res.json()['room']['cases']}
        self.assertEqual(flags, {'A': False, 'B': True, 'C': True, 'D': False})   # 앞 수술·끝난 수술은 그대로
        self.assertFalse(SurgerySchedule.objects.get(id=other.id).on_call)        # 다른 방은 그대로
        self.post(b, on_call=False)
        self.assertFalse(SurgerySchedule.objects.filter(id__in=[b.id, c.id], on_call=True).exists())
        self.assertFalse(SurgerySchedule.objects.get(id=done.id).on_call or SurgerySchedule.objects.get(id=later_done.id).on_call)

    def create(self, **body):
        return self.client.post(reverse('schedule_create'), json.dumps(body), content_type='application/json')

    def test_create_manual_case_kept_on_update_and_deletable(self):
        from .views import update_schedules_from_records
        make(self.user, '101', '08:00', name='A')
        res = self.create(room=' 101 ', time_slot='930', surgery_name='Lap chole', duration='90', patient_name='신환자')
        self.assertEqual(res.status_code, 200, res.content)
        case = SurgerySchedule.objects.get(id=res.json()['id'])
        self.assertEqual((case.room, case.time_slot, case.duration, case.manual, case.date),
                         ('101', '09:30', 90, True, date(2026, 8, 27)))              # 현황판 날짜
        self.assertEqual(self.create(room='101', surgery_name='').status_code, 400)
        self.assertEqual(self.create(room='101', surgery_name='Op', duration='9999').status_code, 400)
        # 파일로 업데이트: 파일에 없는 직접 추가 수술은 유지, 파일의 일반 수술은 그대로 동기화
        update_schedules_from_records([rec('101', '08:00', 'A', 'Op')], self.user, list(SurgerySchedule.objects.filter(user=self.user)))
        self.assertTrue(SurgerySchedule.objects.filter(id=case.id).exists())
        # 직접 추가한 수술도 삭제하면 휴지통으로
        res = self.post(case, delete=True)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(SurgerySchedule.objects.filter(id=case.id).exists())
        self.assertTrue(SurgerySchedule.all_objects.filter(id=case.id, deleted_at__isnull=False).exists())

    def test_manual_case_matched_by_file_becomes_regular(self):
        from .views import update_schedules_from_records
        case = SurgerySchedule.objects.get(id=self.create(room='103', surgery_name='Op', patient_name='홍길동').json()['id'])
        update_schedules_from_records([rec('103', '10:00', '홍길동', 'Op')], self.user, list(SurgerySchedule.objects.filter(user=self.user)))
        case.refresh_from_db()
        self.assertEqual((case.manual, case.time_slot), (False, '10:00'))


class ScheduleTrashTests(TestCase):
    """잘못 들어간 수술 삭제(휴지통) · 복원."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)
        self.a = make(self.user, '101', '08:00', name='A')
        self.b = make(self.user, '101', '10:00', name='B')

    def delete(self, case):
        return self.client.post(reverse('schedule_update', args=[case.id]), json.dumps({'delete': True}),
                                content_type='application/json')

    def trash(self, **body):
        if body:
            return self.client.post(reverse('schedule_trash'), json.dumps(body), content_type='application/json')
        return self.client.get(reverse('schedule_trash'))

    def test_delete_moves_to_trash_and_restore_brings_back_with_memo(self):
        from .models import PatientMemo
        PatientMemo.objects.create(schedule=self.b, content='알레르기')
        res = self.delete(self.b).json()
        self.assertEqual([c['patient_name'] for r in res['board']['rooms'] for c in r['cases']], ['A'])
        self.assertEqual([t['patient_name'] for t in res['trash']], ['B'])
        board = self.client.get(reverse('schedule_dashboard')).context['board']
        self.assertEqual(board['total'], 1)                                   # 현황판·건수에서 빠짐
        res = self.trash(action='restore', id=self.b.id).json()
        self.assertEqual((res['trash'], len(res['board']['rooms'][0]['cases'])), ([], 2))
        self.assertEqual(res['board']['rooms'][0]['cases'][1]['memo'], '알레르기')   # 메모도 그대로

    def test_purge_other_users_and_bad_requests(self):
        self.delete(self.a)
        self.assertEqual(self.trash(action='bogus', id=self.a.id).status_code, 400)
        self.assertEqual(self.trash(action='restore', id=self.b.id).status_code, 404)   # 휴지통에 없는 수술
        other = get_user_model().objects.create_user('o', password='x', is_specially_approved=True)
        self.client.force_login(other)
        self.assertEqual(self.trash().json()['trash'], [])
        self.assertEqual(self.trash(action='restore', id=self.a.id).status_code, 404)
        self.client.force_login(self.user)
        self.assertEqual(self.trash(action='purge', id=self.a.id).json()['trash'], [])
        self.assertFalse(SurgerySchedule.all_objects.filter(id=self.a.id).exists())

    def test_upload_update_keeps_deleted_case_deleted_and_replace_empties_trash(self):
        from .views import apply_records
        self.delete(self.b)
        # 다시 올린 파일에 B 가 있어도 지운 채로, 살아 있는 A 는 그대로 맞춰짐
        apply_records([rec('101', '08:00', 'A', 'Op'), rec('101', '10:30', 'B', 'Op')], self.user, 'update')
        self.assertEqual(list(SurgerySchedule.objects.values_list('patient_name', flat=True)), ['A'])
        self.assertEqual(SurgerySchedule.all_objects.get(id=self.b.id).time_slot, '10:30')
        self.assertEqual(SurgerySchedule.objects.get(patient_name='A').id, self.a.id)
        # 파일에 없으면 휴지통에 그대로 (업데이트가 휴지통을 비우지 않음)
        apply_records([rec('101', '08:00', 'A', 'Op')], self.user, 'update')
        self.assertTrue(SurgerySchedule.all_objects.filter(id=self.b.id).exists())
        apply_records([rec('102', '09:00', 'C', 'Op')], self.user, 'replace')
        self.assertEqual(list(SurgerySchedule.all_objects.values_list('patient_name', flat=True)), ['C'])

    def test_old_trash_is_cleaned_up(self):
        from datetime import timedelta
        from django.utils import timezone
        # 삭제하고 24시간이 지나면 영구 삭제 (그 전에는 복원 가능)
        SurgerySchedule.objects.filter(id=self.a.id).update(deleted_at=timezone.now() - timedelta(hours=25))
        SurgerySchedule.objects.filter(id=self.b.id).update(deleted_at=timezone.now() - timedelta(hours=23))
        self.assertEqual([t['patient_name'] for t in self.trash().json()['trash']], ['B'])
        self.assertFalse(SurgerySchedule.all_objects.filter(id=self.a.id).exists())
        res = self.client.get(reverse('schedule_dashboard'))
        self.assertEqual(res.context['trash_count'], 1)


class RoomReliefTests(TestCase):
    """커피 · 식사 교대: 방마다 오전 커피 / 점심 / 오후 커피 담당."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)

    def act(self, **body):
        body.setdefault('date', '2026-08-27')
        return self.client.post(reverse('schedule_staff'), json.dumps(body), content_type='application/json')

    def state(self, **body):
        res = self.act(**body)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['staff']

    def test_set_replace_move_clear(self):
        s = self.state(action='add', names=['김방킵'])
        self.assertEqual(s['reliefs'], {})
        s = self.state(action='relief', room='101', slot='am', name=' 김방킵 ', role='keeper')
        s = self.state(action='relief', room='101', slot='lunch', name='이교수', role='anes')   # 마취의도 가능
        s = self.state(action='relief', room='102', slot='am', name='김방킵', role='keeper')   # 한 사람이 여러 방
        self.assertEqual(s['reliefs'], {
            '101': {'am': {'name': '김방킵', 'role': 'keeper'}, 'lunch': {'name': '이교수', 'role': 'anes'}},
            '102': {'am': {'name': '김방킵', 'role': 'keeper'}},
        })
        s = self.state(action='relief', room='101', slot='am', name='박방킵', role='keeper')   # 같은 칸은 바뀜
        self.assertEqual(s['reliefs']['101']['am']['name'], '박방킵')
        # 다른 칸으로 옮기기: 원래 칸은 비움
        s = self.state(action='relief', room='103', slot='pm', name='이교수', role='anes', from_room='101', from_slot='lunch')
        self.assertEqual(s['reliefs']['101'], {'am': {'name': '박방킵', 'role': 'keeper'}})
        self.assertEqual(s['reliefs']['103'], {'pm': {'name': '이교수', 'role': 'anes'}})
        s = self.state(action='relief', room='103', slot='pm', name='')                        # 비우기
        self.assertNotIn('103', s['reliefs'])
        # 다른 날짜와는 따로
        self.assertEqual(self.state(date='2026-08-28', action='relief', room='101', slot='am', name='')['reliefs'], {})

    def test_rejects_bad_slot_and_is_per_user(self):
        self.assertEqual(self.act(action='relief', room='101', slot='night', name='김').status_code, 400)
        self.assertEqual(self.act(action='relief', room='', slot='am', name='김').status_code, 400)
        self.state(action='relief', room='101', slot='am', name='김방킵')
        other = get_user_model().objects.create_user('other', password='x')
        other.is_specially_approved = True
        other.save()
        self.client.force_login(other)
        self.assertEqual(self.state(action='relief', room='101', slot='pm', name='')['reliefs'], {})

    def test_dashboard_has_relief_toggle(self):
        res = self.client.get(reverse('schedule_dashboard'))
        self.assertContains(res, 'id="reliefBtn"')       # 현황판 헤더의 '교대' 버튼 (켜면 방마다 한 줄)
        self.assertContains(res, 'id="reliefPop"')
        self.assertContains(res, 'id="reliefSelf" data-relief-pick="자체" data-role="self"')   # 선택 창의 '자체'
        self.assertContains(res, 'class="self-chip" data-self-chip')                         # 끌어다 놓는 '자체'

    def test_self_without_reliever(self):
        # 교대자 없이 자체로: 이름은 '자체'로 고정, 다른 칸으로 옮기고 사람으로 바꾸고 비울 수 있음
        s = self.state(action='relief', room='101', slot='lunch', name='아무거나', role='self')
        self.assertEqual(s['reliefs'], {'101': {'lunch': {'name': '자체', 'role': 'self'}}})
        s = self.state(action='relief', room='102', slot='pm', name='자체', role='self', from_room='101', from_slot='lunch')
        self.assertEqual(s['reliefs'], {'102': {'pm': {'name': '자체', 'role': 'self'}}})
        s = self.state(action='relief', room='102', slot='pm', name='김방킵', role='keeper')   # 사람으로 바꾸기
        self.assertEqual(s['reliefs']['102']['pm'], {'name': '김방킵', 'role': 'keeper'})
        s = self.state(action='relief', room='102', slot='pm', name='', role='self')          # 이름 없어도 자체
        self.assertEqual(s['reliefs']['102']['pm'], {'name': '자체', 'role': 'self'})
        s = self.state(action='relief', room='102', slot='pm', name='')                       # 비우기
        self.assertEqual(s['reliefs'], {})


class OpNameDisplayTests(TestCase):
    """수술명: 자주 쓰는 긴 이름은 줄여서 보여주고(화면만), 마우스를 올리거나 메뉴를 열면 전체 이름."""

    def test_dashboard_has_abbreviations_tooltip_and_full_name_field(self):
        user = get_user_model().objects.create_user('doc', password='x')
        user.is_specially_approved = True
        user.save()
        self.client.force_login(user)
        res = self.client.get(reverse('schedule_dashboard'))
        self.assertContains(res, 'function shortOpName')
        self.assertContains(res, 'id="abbr-data"')                                  # 사용자별 줄임말 목록
        self.assertContains(res, '"abbr": "BCS"')
        self.assertContains(res, 'id="abbrModal"')
        self.assertContains(res, 'opTip.className = "op-tip"')                       # 전체 이름 말풍선
        self.assertContains(res, '<textarea id="opNameInput"')                       # 메뉴: 여러 줄로 전체 표시


class OpAbbreviationApiTests(TestCase):
    """줄임말 목록: 사용자마다 추가·삭제·기본으로 되돌리기. 고친 적이 없으면 기본 목록."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('doc', password='x')
        self.user.is_specially_approved = True
        self.user.save()
        self.client.force_login(self.user)

    def act(self, **body):
        return self.client.post(reverse('schedule_abbreviations'), json.dumps(body), content_type='application/json')

    def items(self):
        return self.client.get(reverse('schedule_dashboard')).context['abbreviations']

    def test_add_remove_reset(self):
        from .op_abbreviations import default_items
        self.assertEqual(self.items(), default_items())
        res = self.act(action='add', phrase='  Thyroid   lobectomy ', abbr='Lobectomy')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['items'][0], {'phrase': 'Thyroid lobectomy', 'abbr': 'Lobectomy'})
        # 같은 표현(대소문자·하이픈 무시)은 줄임말만 바뀜
        items = self.act(action='add', phrase='thyroid-LOBECTOMY', abbr='Lt lob').json()['items']
        self.assertEqual([i['abbr'] for i in items if i['phrase'].lower().replace('-', ' ') == 'thyroid lobectomy'], ['Lt lob'])
        # 기본 목록에 있던 것도 지울 수 있음
        items = self.act(action='remove', phrase='breast conserving surgery').json()['items']
        self.assertNotIn('Breast conserving surgery', [i['phrase'] for i in items])
        self.assertEqual(self.items(), items)
        # 기본 목록으로
        self.assertEqual(self.act(action='reset').json()['items'], default_items())
        self.assertEqual(self.items(), default_items())

    def test_validation_and_per_user(self):
        self.assertEqual(self.act(action='add', phrase='x', abbr='y').status_code, 400)
        self.assertEqual(self.act(action='add', phrase='Something long', abbr='').status_code, 400)
        self.assertEqual(self.act(action='nope').status_code, 400)
        self.act(action='add', phrase='Mine only phrase', abbr='MOP')
        other = get_user_model().objects.create_user('o', password='x')
        other.is_specially_approved = True
        other.save()
        self.client.force_login(other)
        self.assertNotIn('MOP', [i['abbr'] for i in self.items()])
