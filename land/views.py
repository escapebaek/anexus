from datetime import timedelta

from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from accounts.decorators import is_member
from anhub.middleware import visit_totals


def _card(title, text, url, icon):
    # 외부 사이트는 새 탭으로 연다
    return {'title': title, 'text': text, 'url': url, 'icon': icon, 'external': url.startswith('http')}


def surgery_summary(user):
    """수술 현황판 요약 (현황판을 쓰는 특별 승인 회원만): 진행 중 수술 목록과 상태별 수.
    현황판(build_board)과 같은 기준으로 센다."""
    if not (user.is_authenticated and user.is_specially_approved):
        return None
    from schedule.models import SurgerySchedule
    from schedule.views import _room_sort_key, status_group

    counts = {'ongoing': 0, 'pending': 0, 'finished': 0}
    ongoing = []
    for case in SurgerySchedule.objects.filter(user=user).only(
            'room', 'surgery_name', 'status', 'duration', 'started_at', 'hold'):
        group = status_group(case.status)
        counts[group] += 1
        if group == 'ongoing':
            end = case.started_at + timedelta(minutes=case.duration) if case.started_at and case.duration else None
            ongoing.append({
                'room': case.room,
                'surgery_name': case.surgery_name,
                'expected_end': timezone.localtime(end) if end else None,
                'overdue': bool(end and end < timezone.now()),
            })
    if not sum(counts.values()):
        return None
    ongoing.sort(key=lambda c: _room_sort_key(c['room']))
    return {'counts': counts, 'ongoing': ongoing}


def member_feed(user):
    """첫 화면 '내 소식' (승인 회원만): 이어 풀기 · 게시판 공지/최신 글 · Journal Stand 최신 논문.
    한 곳에서 오류가 나도 첫 화면은 떠야 하므로 묶음마다 따로 감쌈."""
    if not is_member(user):
        return None
    feed = {'progress': [], 'notices': [], 'posts': [], 'papers': []}
    try:
        from exam.models import QuizProgress
        feed['progress'] = list(QuizProgress.objects.filter(user=user).order_by('-updated_at')[:2])
    except Exception:
        pass
    try:
        from board.models import Board
        new_since = timezone.now() - timedelta(days=1)
        boards = Board.objects.select_related('author').only('id', 'title', 'created_date', 'is_notice', 'author__username')
        feed['notices'] = list(boards.filter(is_notice=True).order_by('-created_date')[:2])
        feed['posts'] = list(boards.filter(is_notice=False).order_by('-created_date')[:3])
        for b in feed['notices'] + feed['posts']:
            b.is_new = b.created_date >= new_since
    except Exception:
        pass
    try:
        from journal.models import Paper
        feed['papers'] = list(
            Paper.objects.filter(issue__journal__is_active=True)
            .select_related('issue__journal')
            .only('id', 'title', 'short_summary', 'created_date', 'issue__journal__name')
            .order_by('-created_date', '-id')[:3])
    except Exception:
        pass
    return feed


def home(request):
    # 카드가 많지 않아 구역(제목) 없이 한 묶음으로. 자주 쓰는 순서대로 위에서부터
    # (사이트 기능 → 교육용 시뮬레이터·자료 → 학회·병원 링크)
    sections = [
        {
            'id': 'features-all',
            'cols': 4,  # 넓은 화면에서 한 줄 카드 수 (16장 = 4×4)
            'title': '',
            'subtitle': '',
            'cards': [
                _card('Schedule', 'Surgery schedule for today.', reverse('schedule_dashboard'), 'fas fa-calendar-alt'),
                _card('Drug Calculator', 'Adult & pediatric dosages on one page.', reverse('calculator'), 'fas fa-calculator'),
                _card('Coagulation Guideline', 'Find the latest coagulation guidelines.', reverse('coag_index'), 'fas fa-vial'),
                _card('Board', 'Join discussions and share knowledge.', reverse('board_index'), 'fas fa-comments'),
                _card('Questions', 'Practice questions for the board exam.', reverse('question_home'), 'fas fa-question-circle'),
                _card('Anes Chat', 'Chat with other anesthesiologists.', 'https://escapebaek.github.io/chat/', 'fas fa-user-friends'),
                _card('Record', 'Anesthesia record for today.', reverse('anesthesia_record'), 'fas fa-pencil-alt'),
                _card('Journal Stand', 'Read the latest issues from our curated journals.', reverse('journal:journal_stand'), 'fas fa-book-open'),
                _card('Drug Dictionary', 'Find the latest drug information.', reverse('drugdictionary:drug_info'), 'fas fa-pills'),
                _card('Virtual TEE', 'Virtual TEE for education.', 'https://pie.med.utoronto.ca/TEE/TEE_content/TEE_standardViews_intro.html', 'fas fa-heartbeat'),
                _card('Virtual FOB', 'Virtual FOB for education.', 'https://pie.med.utoronto.ca/VB/VB_content/simulation.html', 'fas fa-lungs'),
                _card('NYSORA', 'Renowned educational organization in anesthesiology.', 'https://www.nysora.com/', 'fas fa-book-medical'),
                _card('OrphanAnesthesia', 'Anesthesia care for rare diseases.', 'https://www.orphananesthesia.eu/en/rare-diseases/published-guidelines.html', 'fas fa-dna'),
                _card('ACCRAC', 'Podcast for board examination.', 'https://accrac.com/', 'fas fa-podcast'),
                _card('KSA', 'Korean Society of Anesthesiologists.', 'https://www.anesthesia.or.kr/', 'fas fa-user-md'),
                _card('SNUH Anesthesia', 'More information for alumni.', 'https://dept.snuh.org/dept/AN/index.do', 'fas fa-hospital'),
            ],
        },
    ]
    return render(request, 'land/home.html', {
        'sections': sections,
        'is_member': is_member(request.user),
        'surgeries': surgery_summary(request.user),
        'feed': member_feed(request.user),
        'visits': _visits(),
    })


def _visits():
    try:
        total, today = visit_totals()
    except Exception:           # 방문 수를 못 읽어도 첫 화면은 떠야 함
        return None
    return {'total': total, 'today': today}
