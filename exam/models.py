from django.db import models
from django.conf import settings  # settings.AUTH_USER_MODEL을 사용하기 위해 추가
from django.contrib.auth import get_user_model  # User 모델을 가져오기 위해 추가
import re

class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.name


class Exam(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    date_created = models.DateTimeField(auto_now_add=True)
    display_order = models.PositiveIntegerField(default=0, help_text="표시 순서 (숫자가 작을수록 먼저 표시)")
    is_special = models.BooleanField(default=False, help_text="특별 승인된 사용자(is_specially_approved)에게만 표시")

    class Meta:
        ordering = ['display_order', 'date_created']

    def __str__(self):
        return self.title


class Question(models.Model):
    exam = models.ForeignKey(
        Exam, on_delete=models.CASCADE, related_name='questions'
    )
    question_text = models.TextField()
    image = models.ImageField(upload_to='question_images/', blank=True, null=True)
    
    # 새로 추가: 유튜브 동영상 URL 필드
    youtube_url = models.URLField(blank=True, null=True, help_text="유튜브 동영상 URL을 입력하세요")
    
    option1 = models.CharField(max_length=200, default='default')
    option2 = models.CharField(max_length=200, default='default')
    option3 = models.CharField(max_length=200, default='default')
    option4 = models.CharField(max_length=200, default='default')
    option5 = models.CharField(max_length=200, default='default')
    correct_option = models.CharField(max_length=200, default='default')
    comment = models.TextField(default='default')  # Supports multiline comments
    comment_image = models.ImageField(upload_to='question_images/', blank=True, null=True)
    
    # 해설용 유튜브 동영상 URL 필드 (중복 제거)
    comment_youtube_url = models.URLField(blank=True, null=True, help_text="해설용 유튜브 동영상 URL을 입력하세요")
    
    order = models.PositiveIntegerField(default=0)
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True
    )

    class Meta:
        ordering = ['order']

    def __str__(self):
        return self.question_text

    def option_list(self):
        """화면에 보여줄 선택지 [(번호, 기호, 내용)] — 비어 있거나 'default' 인 칸은 빼고,
        내용 앞의 '㉮ '·'가. ' 같은 기호는 떼어 기호 자리에 한 번만 보여준다."""
        from .grading import is_blank_option, split_option_label
        options = []
        for i in range(1, 6):
            text = getattr(self, f"option{i}")
            if not is_blank_option(text):
                options.append((i, *split_option_label(text, i)))
        return options

    def answer_number(self):
        """정답 선택지 번호(1~5). 정답이 없거나 '미정'이면 None — 연습 모드 즉시 채점용."""
        from .grading import answer_index
        return answer_index(self.correct_option)
    
    def get_youtube_embed_id(self):
        """유튜브 URL에서 동영상 ID를 추출하는 메서드"""
        if not self.youtube_url:
            return None
        
        url = self.youtube_url.strip()
        
        patterns = [
            # 표준 watch URL: youtube.com/watch?v=VIDEO_ID (v가 처음에 오거나 중간에 오는 경우 모두 처리)
            r'(?:https?://)?(?:www\.)?youtube\.com/watch\?(?:.*&)?v=([a-zA-Z0-9_-]{11})',
            r'(?:https?://)?(?:www\.)?youtube\.com/watch\?v=([a-zA-Z0-9_-]{11})',
            # 짧은 URL: youtu.be/VIDEO_ID
            r'(?:https?://)?(?:www\.)?youtu\.be/([a-zA-Z0-9_-]{11})',
            # 임베드 URL: youtube.com/embed/VIDEO_ID
            r'(?:https?://)?(?:www\.)?youtube\.com/embed/([a-zA-Z0-9_-]{11})',
            # Shorts URL: youtube.com/shorts/VIDEO_ID
            r'(?:https?://)?(?:www\.)?youtube\.com/shorts/([a-zA-Z0-9_-]{11})',
            # youtube-nocookie.com 임베드
            r'(?:https?://)?(?:www\.)?youtube-nocookie\.com/embed/([a-zA-Z0-9_-]{11})',
            # v/ 형식: youtube.com/v/VIDEO_ID
            r'(?:https?://)?(?:www\.)?youtube\.com/v/([a-zA-Z0-9_-]{11})',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None
    
    def get_comment_youtube_embed_id(self):
        """해설용 유튜브 URL에서 동영상 ID를 추출하는 메서드"""
        if not self.comment_youtube_url:
            return None
        
        url = self.comment_youtube_url.strip()
        
        patterns = [
            # 표준 watch URL: youtube.com/watch?v=VIDEO_ID (v가 처음에 오거나 중간에 오는 경우 모두 처리)
            r'(?:https?://)?(?:www\.)?youtube\.com/watch\?(?:.*&)?v=([a-zA-Z0-9_-]{11})',
            r'(?:https?://)?(?:www\.)?youtube\.com/watch\?v=([a-zA-Z0-9_-]{11})',
            # 짧은 URL: youtu.be/VIDEO_ID
            r'(?:https?://)?(?:www\.)?youtu\.be/([a-zA-Z0-9_-]{11})',
            # 임베드 URL: youtube.com/embed/VIDEO_ID
            r'(?:https?://)?(?:www\.)?youtube\.com/embed/([a-zA-Z0-9_-]{11})',
            # Shorts URL: youtube.com/shorts/VIDEO_ID
            r'(?:https?://)?(?:www\.)?youtube\.com/shorts/([a-zA-Z0-9_-]{11})',
            # youtube-nocookie.com 임베드
            r'(?:https?://)?(?:www\.)?youtube-nocookie\.com/embed/([a-zA-Z0-9_-]{11})',
            # v/ 형식: youtube.com/v/VIDEO_ID
            r'(?:https?://)?(?:www\.)?youtube\.com/v/([a-zA-Z0-9_-]{11})',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        return None


User = get_user_model()  # 현재 프로젝트에서 사용 중인 사용자 모델을 가져옴

class ExamResult(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    # [수정 1] exam 필드를 nullable/blank 가능하게 변경
    exam = models.ForeignKey(
        Exam, on_delete=models.CASCADE, null=True, blank=True
    )

    # [수정 2] 카테고리 전용 결과 저장을 위한 필드 추가
    category_name = models.CharField(max_length=100, null=True, blank=True)

    date_taken = models.DateTimeField(auto_now_add=True)
    num_correct = models.IntegerField()
    num_incorrect = models.IntegerField()
    num_unanswered = models.IntegerField()
    num_noanswer = models.IntegerField(default=0)
    detailed_results = models.JSONField()  # 각 문제별 결과를 저장

    def __str__(self):
        # exam이 있으면 "유저-시험제목", 없으면 "유저-카테고리명"
        if self.exam:
            return f'{self.user.username} - {self.exam.title} ({self.date_taken})'
        elif self.category_name:
            return f'{self.user.username} - [Category] {self.category_name} ({self.date_taken})'
        return f'{self.user.username} - {self.date_taken}'


class Bookmark(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    question = models.ForeignKey(Question, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'question')

class QuizProgress(models.Model):
    """풀다가 멈춘 문제 풀이 (이어 풀기). 사용자 × 풀이 화면(key) 마다 하나.
    key 는 풀이 화면의 quiz key (exam_3 · category_<slug> · bookmarked · review_all · retry_12 …).
    답을 고르거나 문제를 넘길 때 브라우저가 저장하고, 제출하면 지운다. 다른 기기에서 열어도 이어서 풀 수 있음."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='quiz_progress')
    key = models.CharField(max_length=120)
    url = models.CharField(max_length=300)              # 다시 열 주소 (사이트 안의 /exam/... 만)
    title = models.CharField(max_length=200, blank=True)
    answers = models.JSONField(default=dict)            # {문제 ID: 고른 보기 번호}
    flags = models.JSONField(default=list)              # 표시한 문제 ID
    current = models.CharField(max_length=20, blank=True)   # 멈춘 문제 ID
    total = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'key')

    @property
    def answered(self):
        return len(self.answers or {})

    @property
    def pct(self):
        return round(self.answered / self.total * 100) if self.total else 0

    def __str__(self):
        return f'{self.user} {self.key} {self.answered}/{self.total}'
