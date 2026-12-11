import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class HomeTests(TestCase):
    def make_user(self, **extra):
        return get_user_model().objects.create_user('u', 'u@example.com', 'S3cure-pass!', **extra)

    def test_cards_in_one_group_in_requested_order(self):
        res = self.client.get(reverse('home'))
        self.assertEqual(len(res.context['sections']), 1)   # 구역 구분 없이 한 묶음
        cards = res.context['sections'][0]['cards']
        self.assertEqual(len(cards), 16)
        self.assertNotIn('Trends in Anesthesia', [c['title'] for c in cards])   # 추후 개발 후 다시 추가
        # 요청한 순서가 맨 앞, 나머지는 그 뒤
        self.assertEqual([c['title'] for c in cards[:8]], [
            'Schedule', 'Drug Calculator', 'Coagulation Guideline', 'Board', 'Questions',
            'Anes Chat', 'Record', 'Journal Stand',
        ])
        # 외부 링크는 external 로 표시 (새 탭)
        external = {c['title'] for c in cards if c['external']}
        self.assertIn('Anes Chat', external)
        self.assertFalse({'Board', 'Schedule', 'Coagulation Guideline', 'Drug Dictionary'} & external)
        self.assertTrue({'KSA', 'NYSORA', 'ACCRAC', 'Virtual TEE'} <= external)

    def test_anonymous_cards_go_to_login(self):
        res = self.client.get(reverse('home'))
        self.assertContains(res, '로그인 후 이용', count=16)
        self.assertContains(res, 'href="%s?next=/board/"' % reverse('login'))
        self.assertContains(res, '?next=https%3A//www.nysora.com/')
        self.assertNotContains(res, 'href="https://www.nysora.com/"')

    def test_pending_member_sees_locked_cards(self):
        self.client.force_login(self.make_user(is_approved=False))
        res = self.client.get(reverse('home'))
        self.assertContains(res, 'is-locked', count=16)
        self.assertNotContains(res, 'href="/board/"')

    def test_member_gets_links_and_new_tabs_are_safe(self):
        self.client.force_login(self.make_user(is_approved=True))
        res = self.client.get(reverse('home'))
        html = res.content.decode()
        self.assertIn('href="/board/"', html)
        self.assertIn('href="https://www.nysora.com/" target="_blank" rel="noopener noreferrer"', html)
        # 새 탭으로 여는 링크는 모두 noopener
        for tag in re.findall(r'<a [^>]*target="_blank"[^>]*>', html):
            self.assertIn('rel="noopener noreferrer"', tag)
        # 내부 기능은 같은 탭에서 연다
        self.assertNotRegex(html, r'href="/board/"[^>]*target="_blank"')

    def test_specially_approved_member_is_member(self):
        self.client.force_login(self.make_user(is_approved=False, is_specially_approved=True))
        self.assertContains(self.client.get(reverse('home')), 'href="/board/"')


class SurgerySummaryTests(TestCase):
    """현황판을 쓰는 회원에게는 랜딩에 진행 중 수술을 보여준다."""

    def make_case(self, user, room, status, **extra):
        from datetime import date
        from schedule.models import SurgerySchedule
        return SurgerySchedule.objects.create(
            user=user, date=date(2026, 9, 27), room=room, time_slot='08:00', surgery_name=f'Op {room}',
            department='GS', surgeon='김', duration=extra.pop('duration', 60), patient_name='환자',
            patient_info='1', status=status, **extra)

    def test_shows_ongoing_cases_and_counts(self):
        from datetime import timedelta
        from django.utils import timezone
        user = get_user_model().objects.create_user('sp', 'sp@example.com', 'x', is_approved=True, is_specially_approved=True)
        self.make_case(user, '102', '진행중', started_at=timezone.now() - timedelta(minutes=90))   # 60분 예정 → 초과
        self.make_case(user, '101', '진행중', started_at=timezone.now())
        self.make_case(user, '103', '예정')
        self.make_case(user, '104', '완료')
        self.client.force_login(user)
        res = self.client.get(reverse('home'))
        s = res.context['surgeries']
        self.assertEqual(s['counts'], {'ongoing': 2, 'pending': 1, 'finished': 1})
        self.assertEqual([c['room'] for c in s['ongoing']], ['101', '102'])
        self.assertEqual([c['overdue'] for c in s['ongoing']], [False, True])
        self.assertContains(res, 'class="lp-or"')
        self.assertContains(res, '예정 초과')

    def test_hidden_for_others_and_without_schedule(self):
        member = get_user_model().objects.create_user('m', 'm@example.com', 'x', is_approved=True)
        self.make_case(member, '101', '진행중')
        self.client.force_login(member)
        self.assertNotContains(self.client.get(reverse('home')), 'class="lp-or"')   # 현황판 권한 없음
        special = get_user_model().objects.create_user('s2', 's2@example.com', 'x', is_specially_approved=True)
        self.client.force_login(special)
        self.assertNotContains(self.client.get(reverse('home')), 'class="lp-or"')   # 등록된 일정 없음


class MemberFeedTests(TestCase):
    """첫 화면 '내 소식': 승인 회원에게만 이어 풀기 · 게시판(공지/최신 글) · Journal 최신 논문."""

    def test_member_sees_progress_notices_and_posts(self):
        from board.models import Board
        from exam.models import QuizProgress
        user = get_user_model().objects.create_user('fm', 'fm@example.com', 'x', is_approved=True)
        for i in range(3):
            Board.objects.create(title=f'notice {i}', contents='x', author=user, is_notice=True)
        for i in range(5):
            Board.objects.create(title=f'post {i}', contents='x', author=user)
        QuizProgress.objects.create(user=user, key='exam_1', url='/exam/1/questions/', title='2023년 기출',
                                    answers={'1': 2, '2': 3}, total=40)
        self.client.force_login(user)
        res = self.client.get(reverse('home'))
        feed = res.context['feed']
        self.assertEqual([b.title for b in feed['notices']], ['notice 2', 'notice 1'])   # 최신 공지 2개
        self.assertEqual([b.title for b in feed['posts']], ['post 4', 'post 3', 'post 2'])  # 최신 글 3개 (공지 제외)
        self.assertEqual(feed['progress'][0].pct, 5)
        self.assertContains(res, '이어 풀기')
        self.assertContains(res, '2023년 기출')
        self.assertContains(res, 'notice 2')

    def test_hidden_for_anonymous_and_pending(self):
        res = self.client.get(reverse('home'))
        self.assertIsNone(res.context['feed'])
        self.assertNotContains(res, '이어 풀기')
        pending = get_user_model().objects.create_user('fp', 'fp@example.com', 'x')
        self.client.force_login(pending)
        self.assertIsNone(self.client.get(reverse('home')).context['feed'])


class VisitCounterTests(TestCase):
    UA = {'HTTP_USER_AGENT': 'Mozilla/5.0 (iPhone)'}

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def total(self):
        from land.models import DailyVisit
        return sum(DailyVisit.objects.values_list('count', flat=True))

    def test_counts_once_per_browser_visit(self):
        res = self.client.get(reverse('home'), **self.UA)
        self.assertEqual(self.total(), 1)
        self.assertIn('anx_visit', res.cookies)
        self.client.get(reverse('home'), **self.UA)          # 쿠키가 살아 있으면 같은 방문
        self.client.get(reverse('login'), **self.UA)
        self.assertEqual(self.total(), 1)
        self.client.cookies.pop('anx_visit')                  # 30분 지나 쿠키가 사라지면 새 방문
        self.client.get(reverse('home'), **self.UA)
        self.assertEqual(self.total(), 2)

    def test_bots_and_non_pages_are_not_counted(self):
        from django.test import Client
        Client().get(reverse('home'), HTTP_USER_AGENT='Googlebot/2.1')
        Client().get(reverse('home'))                         # 브라우저 정보 없음
        Client().get('/health/', **self.UA)
        Client().post(reverse('login'), {}, **self.UA)
        self.assertEqual(self.total(), 0)

    def test_landing_shows_totals(self):
        from datetime import timedelta
        from django.utils import timezone
        from land.models import DailyVisit
        DailyVisit.objects.create(date=timezone.localdate() - timedelta(days=1), count=40)
        res = self.client.get(reverse('home'), **self.UA)     # 이 방문이 오늘 1회
        self.assertEqual(res.context['visits'], {'total': 40, 'today': 0})   # 표시는 방문을 세기 전 값
        res = self.client.get(reverse('home'), **self.UA)
        self.assertContains(res, 'TOTAL VISITS')
        self.assertContains(res, 'data-count="41"')


class RootIconTests(TestCase):
    """도메인 바로 아래의 아이콘 주소 (새 탭·즐겨찾기·검색 결과·아이폰 홈 화면이 찾는 곳)."""

    def test_root_icons_are_served(self):
        for url, ctype in [('/favicon.ico', 'image/'), ('/favicon.svg', 'image/svg+xml'),
                           ('/apple-touch-icon.png', 'image/png'), ('/apple-touch-icon-precomposed.png', 'image/png')]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, url)
            self.assertTrue(res['Content-Type'].startswith(ctype), (url, res['Content-Type']))
            self.assertGreater(len(b''.join(res.streaming_content)), 100, url)
