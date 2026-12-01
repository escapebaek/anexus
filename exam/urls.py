from django.urls import path
from . import views
from .views import exam_results, save_exam_results

urlpatterns = [
    path('', views.exam_list, name='exam_list'),
    path('<int:exam_id>/', views.exam_detail, name='exam_detail'),
    path('<int:exam_id>/questions/', views.question_list, name='question_list'),
    path('save_exam_results/', save_exam_results, name='save_exam_results'),
    path('exam_results/', exam_results, name='exam_results'),
    path('result/<int:result_id>/retry/', views.retry_result, name='retry_result'),
    
    # results history and analytics
    path('my_results/', views.my_results, name='my_results'),
    path('analytics/exam/<int:exam_id>/', views.exam_analytics, name='exam_analytics'),
    path('analytics/overview/', views.analytics_overview, name='analytics_overview'),
    path('analytics/exams/', views.exam_stats_list, name='exam_stats_list'),
    path('review/', views.review_wrong, name='review_wrong'),
    path('analytics/result/<int:result_id>/', views.result_analytics, name='result_analytics'),
    path('result/<int:result_id>/delete/', views.delete_result, name='delete_result'),
    
    # Export functionality
    path('analytics/export/csv/', views.export_analytics_csv, name='export_analytics_csv'),
    
    # category
    path('categories/', views.category_list, name='category_list'),
    # 카테고리 이름에 어떤 글자가 와도 되게 (예: '감시·장비', 'A/B')
    path('categories/<path:category_name>/', views.category_questions, name='category_questions'),
    
    # bookmark
    path('bookmarked/', views.bookmarked_questions, name='bookmarked_questions'),
    path('bookmark/<int:question_id>/', views.toggle_bookmark, name='toggle_bookmark'),
    path('question_home/', views.question_home, name='question_home'),
    path('progress/', views.quiz_progress, name='quiz_progress'),   # 이어 풀기 저장·불러오기
]