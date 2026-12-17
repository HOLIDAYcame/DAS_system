from django.contrib import admin

from .models import (
    BoardPost,
    Budget,
    BudgetItem,
    CouncilMember,
    DashboardPoll,
    DashboardPollOption,
    DirectMessage,
    ElectionCandidate,
    ElectionConference,
    ElectionPoll,
    Event,
    EventAttendance,
    EventRaffleWinner,
    InfoArticle,
    Initiative,
    MerchReward,
    NewsPost,
    NormativeDocument,
    Notification,
    QuizQuestion,
    WorkPlan,
    WorkPlanItem,
)


class WorkPlanItemInline(admin.TabularInline):
    model = WorkPlanItem
    extra = 1


class ElectionCandidateInline(admin.TabularInline):
    model = ElectionCandidate
    extra = 2


@admin.register(ElectionConference)
class ElectionConferenceAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "date",
        "is_visible",
        "is_voting_open",
        "results_published",
    )
    list_filter = ("is_visible", "is_voting_open")


@admin.register(ElectionPoll)
class ElectionPollAdmin(admin.ModelAdmin):
    list_display = ("title", "conference", "sector", "is_open")
    list_filter = ("conference", "sector", "is_open")
    inlines = [ElectionCandidateInline]


@admin.register(WorkPlan)
class WorkPlanAdmin(admin.ModelAdmin):
    list_display = ("academic_year", "created_by", "created_at")
    inlines = [WorkPlanItemInline]


class BudgetItemInline(admin.TabularInline):
    model = BudgetItem
    extra = 1


@admin.register(Budget)
class BudgetAdmin(admin.ModelAdmin):
    list_display = ("title", "event", "status", "created_by", "created_at")
    list_filter = ("status", "created_at")
    inlines = [BudgetItemInline]


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "date", "points", "created_by")
    list_filter = ("category", "date")


@admin.register(EventAttendance)
class EventAttendanceAdmin(admin.ModelAdmin):
    list_display = ("event", "student", "points_awarded", "marked_by")
    list_filter = ("event",)


@admin.register(NewsPost)
class NewsPostAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "is_pinned", "created_at")


@admin.register(BudgetItem)
class BudgetItemAdmin(admin.ModelAdmin):
    list_display = ("title", "quantity", "estimated_cost", "status", "created_at")
    list_filter = ("status",)


@admin.register(InfoArticle)
class InfoArticleAdmin(admin.ModelAdmin):
    list_display = ("title", "is_faq", "order")
    list_filter = ("is_faq",)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "recipient", "sender", "is_read", "created_at")
    list_filter = ("category", "is_read", "created_at")


@admin.register(DirectMessage)
class DirectMessageAdmin(admin.ModelAdmin):
    list_display = ("sender", "recipient", "is_read", "created_at")
    list_filter = ("is_read", "created_at")


@admin.register(CouncilMember)
class CouncilMemberAdmin(admin.ModelAdmin):
    list_display = ("role_title", "full_name", "room_number", "phone", "order")
    list_editable = ("order",)


@admin.register(EventRaffleWinner)
class EventRaffleWinnerAdmin(admin.ModelAdmin):
    list_display = ("event", "student", "prize", "drawn_by", "created_at")
    list_filter = ("event", "created_at")


@admin.register(MerchReward)
class MerchRewardAdmin(admin.ModelAdmin):
    list_display = ("student", "milestone", "is_claimed", "prize_given", "claimed_at")
    list_filter = ("is_claimed", "milestone")


class DashboardPollOptionInline(admin.TabularInline):
    model = DashboardPollOption
    extra = 3


@admin.register(NormativeDocument)
class NormativeDocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "doc_number", "order")
    list_filter = ("category",)


@admin.register(QuizQuestion)
class QuizQuestionAdmin(admin.ModelAdmin):
    list_display = ("topic", "question_text", "correct_option", "is_active")
    list_filter = ("topic", "is_active")


@admin.register(DashboardPoll)
class DashboardPollAdmin(admin.ModelAdmin):
    list_display = ("title", "is_active", "created_by", "created_at")
    list_filter = ("is_active",)
    inlines = [DashboardPollOptionInline]


@admin.register(Initiative)
class InitiativeAdmin(admin.ModelAdmin):
    list_display = ("title", "is_anonymous_appeal", "status", "author", "created_at")
    list_filter = ("is_anonymous_appeal", "status", "created_at")


@admin.register(BoardPost)
class BoardPostAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "author", "price", "is_closed", "created_at")
    list_filter = ("category", "is_closed", "created_at")
