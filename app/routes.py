from functools import wraps
import re
import os

from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

from app.data.modules import AREA_SUMMARY, MODULES, get_module
from app.services.auth_service import (
    create_guest_student,
    create_student,
    create_teacher,
    get_student,
    get_teacher,
    list_reports,
    list_teachers,
    reports_for_teacher,
    send_report,
    toggle_teacher,
    update_student_avatar,
    verify_admin,
    verify_student,
    verify_teacher,
)
from app.services.dashboard_service import student_dashboard, student_profile, teacher_overview
from app.services.assignment_service import (
    accept_consent,
    append_chat,
    build_assignment_chat_prompt,
    build_assignment_review_prompt,
    clean_ai_text,
    delete_task,
    fallback_assignment_chat,
    fallback_assignment_review,
    format_duration,
    get_task,
    has_consent,
    list_submissions as list_assignment_submissions,
    list_tasks as list_assignment_tasks,
    save_submission as save_assignment_submission,
    start_attempt,
    update_teacher_review,
    upsert_task,
    owned_attempt,
)
from app.services.compare_assignment_service import (
    delete_compare_package,
    get_compare_package,
    list_compare_packages,
    list_compare_submissions,
    save_compare_submission,
    update_compare_submission_review,
    upsert_compare_package,
    evaluate_compare,
)
from app.services.debate_config_service import (
    allocate_debate_topic,
    criteria_to_text,
    debate_config,
    delete_debate_topic,
    get_topic,
    update_debate_mode,
    upsert_debate_topic,
)
from app.services.debate_service import RANKS, get_rank, judge_debate
from app.services.evaluation_bank import (
    ERROR_ITEMS,
    TRUST_ITEMS,
    get_error_item,
    get_trust_item,
    public_error_item,
    public_trust_item,
    score_trust,
)
from app.services.gemini_client import GeminiClient, GeminiClientError
from app.services.human_first_service import (
    HUMAN_FIRST_QUESTIONS,
    build_ai_after_human_prompt,
    get_human_first_question,
)
from app.services.prompt_service import PROMPT_SCENARIOS, RUBRIC, score_prompt
from app.services.reflection_store import (
    REFLECTION_QUESTIONS,
    build_reflection_draft_prompt,
    fallback_reflection_draft,
    parse_reflection_draft,
    recent_reflections,
    save_reflection,
    transfer_reflections,
)
from app.services.teacher_content_service import (
    ARGUMENT_BUCKETS,
    delete_argument_package,
    delete_detective_case,
    get_argument_package,
    get_detective_case,
    list_argument_packages,
    list_detective_cases,
    list_detective_fields,
    pieces_to_text,
    public_detective_case,
    score_argument_package,
    score_detective_case,
    evaluate_detection,
    save_argument_submission,
    save_detective_submission,
    list_teacher_content_submissions,
    update_teacher_content_review,
    upsert_argument_package,
    upsert_detective_case,
)
from app.services.student_store import record_student_activity, student_activities, transfer_student_activity
from app.services.socratic_service import (
    BOARD_KEYS,
    SOCRATIC_MODES,
    SOCRATIC_STAGES,
    build_socratic_prompt,
    fallback_socratic_response,
    normalize_socratic_mode,
    parse_socratic_response,
)
from app.services.learning_analytics import SELF_ASSESSMENT, save_self_assessment, save_chatbot_rating, learning_overview
from app.services.auth_service import update_student_class
from app.services.storage import load_json, update_json

main_bp = Blueprint("main", __name__)
TEACHER_MODULE_SLUG = "che-do-giao-vien"
CRITIC_ASSISTANT_SLUG = "tro-li-phan-bien"
TEACHER_PAGES = {
    "overview": {"label": "Tổng quan", "icon": "layout-dashboard"},
    "debate": {"label": "Đấu trường", "icon": "swords"},
    "detective": {"label": "Thám tử thông tin", "icon": "map"},
    "argument": {"label": "Bản đồ lập luận", "icon": "workflow"},
    "compare": {"label": "Đánh giá lập luận AI", "icon": "copy-check"},
    "assignments": {"label": "Nhiệm vụ học tập", "icon": "clipboard-check"},
    "submissions": {"label": "Bài nộp", "icon": "shield-check"},
    "students": {"label": "Học sinh", "icon": "users"},
    "reports": {"label": "Báo cáo", "icon": "bar-chart-3"},
}
CRITIC_ASSISTANT_CHILD_SLUGS = [
    "so-sanh-ba-cau-tra-loi",
    "prompt-phan-bien",
]
HIDDEN_STUDENT_MODULE_SLUGS = {
    "tin-hay-khong-tin",
    "con-nguoi-truoc-ai-sau",
    "ai-co-tinh-sai",
    "dau-truong-lap-luan",
}
CRITIC_ASSISTANT_MODULE = {
    "number": "00",
    "slug": CRITIC_ASSISTANT_SLUG,
    "title": "Trợ lí phản biện",
    "area": "Phòng luyện phản biện",
    "area_key": "training",
    "icon": "sparkles",
    "image": "images/modules/tro-li-phan-bien.png",
    "description": "Bộ trợ lí luyện đánh giá câu trả lời AI và viết prompt phản biện.",
    "status": "4 công cụ",
    "progress": 58,
    "route_label": "Mở trợ lí",
}
ALLOWED_AVATAR_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
STUDENT_MODULES = [module for module in MODULES if module["slug"] != TEACHER_MODULE_SLUG]


def _module_with_existing_image(module):
    if not module:
        return None
    item = dict(module)
    image = item.get("image")
    if image:
        image_path = os.path.join(os.path.dirname(__file__), "static", image.replace("/", os.sep))
        if not os.path.exists(image_path):
            item["image"] = None
    return item


CRITIC_ASSISTANT_CHILD_MODULES = [
    {**_module_with_existing_image(get_module(slug)), "number": f"{index:02d}"}
    for index, slug in enumerate(CRITIC_ASSISTANT_CHILD_SLUGS, start=1)
    if get_module(slug)
]
_DISPLAY_MODULES = []
for module in STUDENT_MODULES:
    if module["slug"] in HIDDEN_STUDENT_MODULE_SLUGS:
        continue
    _DISPLAY_MODULES.append(_module_with_existing_image(module))
_DISPLAY_MODULES.sort(
    key=lambda module: {
        "nhiem-vu": 0,
        "chatbot-socratic": 1,
        "so-sanh-ba-cau-tra-loi": 2,
        "prompt-phan-bien": 3,
    }.get(module["slug"], 10)
)
STUDENT_NAV_MODULES = [{**module, "number": f"{index:02d}"} for index, module in enumerate(_DISPLAY_MODULES, start=1)]
STUDENT_AREA_SUMMARY = [
    {
        **area,
        "count": sum(1 for module in STUDENT_NAV_MODULES if module["area_key"] == area["key"]),
    }
    for area in AREA_SUMMARY
    if any(module["area_key"] == area["key"] for module in STUDENT_NAV_MODULES)
]


def _auth_failure(role):
    if request.path.startswith("/api/"):
        messages = {
            "student": "Bạn cần đăng nhập học sinh để lưu dữ liệu học tập.",
            "teacher": "Bạn cần đăng nhập giáo viên để xem dữ liệu này.",
            "admin": "Bạn cần đăng nhập admin để dùng chức năng này.",
        }
        return jsonify({"error": messages.get(role, "Bạn cần đăng nhập.")}), 401
    return redirect(url_for("main.login", role=role, next=request.path))


def _set_student_session(student, is_guest=False):
    session.clear()
    session["role"] = "student"
    session["student_username"] = student["username"]
    session["student_name"] = student["name"]
    if is_guest or student.get("anonymous"):
        session["student_guest"] = True


def _start_guest_session():
    student = create_guest_student()
    _set_student_session(student, is_guest=True)
    return student


def _merge_guest_student_data(target_student, guest_username):
    if not target_student or not guest_username or target_student["username"] == guest_username:
        return
    guest_student = get_student(guest_username)
    transfer_student_activity(guest_username, target_student["username"])
    transfer_reflections(guest_username, target_student["username"])
    if guest_student and guest_student.get("avatar_filename") and not target_student.get("avatar_filename"):
        update_student_avatar(target_student["username"], guest_student["avatar_filename"])


def student_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        student = get_student(session.get("student_username")) if session.get("role") == "student" else None
        if student:
            return view(*args, **kwargs)
        if not request.path.startswith("/api/") and session.get("role") in (None, "student"):
            _start_guest_session()
            return view(*args, **kwargs)
        if session.get("role") != "student" or not student:
            return _auth_failure("student")
        return view(*args, **kwargs)

    return wrapped


def teacher_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        teacher = get_teacher(session.get('teacher_username')) if session.get('role') == 'teacher' else None
        if not teacher or not teacher.get('active'):
            return _auth_failure("teacher")
        resources = {
            'teacher_compare_package_save': (list_compare_packages, 'package_id', True),
            'teacher_compare_package_delete': (list_compare_packages, 'package_id', False),
            'teacher_argument_package_save': (list_argument_packages, 'package_id', True),
            'teacher_argument_package_delete': (list_argument_packages, 'package_id', False),
            'teacher_detective_case_save': (list_detective_cases, 'case_id', True),
            'teacher_detective_case_delete': (list_detective_cases, 'case_id', False),
            'teacher_assignment_task_save': (list_assignment_tasks, 'task_id', True),
            'teacher_assignment_task_delete': (list_assignment_tasks, 'task_id', False),
            'teacher_assignment_submission_review': (lambda: list_assignment_submissions(limit=100000), 'submission_id', False),
            'teacher_compare_submission_review': (lambda: list_compare_submissions(limit=100000), 'submission_id', False),
            'teacher_content_submission_review': (lambda: list_teacher_content_submissions(limit=100000), 'submission_id', False),
        }
        if view.__name__ in resources:
            loader, key, from_form = resources[view.__name__]
            resource_id = request.form.get(key) if from_form else kwargs.get(key)
            if resource_id:
                item = next((p for p in loader() if p.get('id') == resource_id), None)
                if not item or item.get('teacher_username') != teacher['username']:
                    abort(404)
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin":
            return _auth_failure("admin")
        return view(*args, **kwargs)

    return wrapped


AVATAR_UPLOAD_TARGETS = {"ho-so-nang-luc", "nhat-ky-phan-tu-ai"}


def _avatar_target_slug():
    target = request.form.get("next") or request.args.get("next") or "ho-so-nang-luc"
    return target if target in AVATAR_UPLOAD_TARGETS else "ho-so-nang-luc"


def _avatar_redirect(message_key, message, target_slug=None):
    slug = target_slug or _avatar_target_slug()
    return redirect(url_for("main.module_detail", slug=slug, **{message_key: message}))


def _avatar_error_redirect(message, target_slug=None):
    return _avatar_redirect("avatar_error", message, target_slug)


def _allowed_avatar(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_AVATAR_EXTENSIONS


def _login_destination(role):
    next_path = request.args.get("next", "")
    default_paths = {
        "student": url_for("main.app_home"),
        "teacher": url_for("main.teacher_dashboard"),
        "admin": url_for("main.admin_dashboard"),
    }
    allowed_prefixes = {
        "student": ("/app", "/student"),
        "teacher": ("/teacher",),
        "admin": ("/admin",),
    }
    if role == "student":
        return default_paths["student"]
    if next_path.startswith("/") and not next_path.startswith("//"):
        if any(next_path.startswith(prefix) for prefix in allowed_prefixes.get(role, ())):
            return next_path
    return default_paths.get(role, url_for("main.app_home"))


@main_bp.get("/")
def landing():
    return render_template("pages/landing.html", modules=STUDENT_NAV_MODULES)


@main_bp.get("/start")
def start_learning():
    student = get_student(session.get("student_username")) if session.get("role") == "student" else None
    if student and not session.get("student_guest"):
        return redirect(url_for("main.app_home"))
    return redirect(url_for("main.login", role="student", next=url_for("main.app_home")))


@main_bp.get("/app")
@student_required
def app_home():
    return render_template("pages/landing.html", modules=STUDENT_NAV_MODULES)


def _debate_view_context(**extra):
    module = get_module("dau-truong-lap-luan")
    topic_index = extra.pop("topic_index", 0)
    try:
        topic_index = int(topic_index)
    except (TypeError, ValueError):
        topic_index = 0
    rank_points = session.setdefault("debate_rank_points", 180)
    current_rank = get_rank(rank_points)
    current_rank_index = RANKS.index(current_rank)
    next_rank = RANKS[current_rank_index + 1] if current_rank_index + 1 < len(RANKS) else None
    if next_rank:
        rank_progress = max(0, min(100, rank_points - current_rank["min"]))
    else:
        rank_progress = 100
    context = {
        "module": module,
        "modules": STUDENT_NAV_MODULES,
        "topics": debate_config()["topics"],
        "ranks": RANKS,
        "rank": current_rank,
        "next_rank": next_rank,
        "rank_progress": rank_progress,
        "rank_points": rank_points,
        "topic_index": topic_index,
    }
    context.update(extra)
    return context


@main_bp.get("/app/modules/dau-truong-lap-luan/matching")
@student_required
def debate_matching():
    topic_index, _topic = allocate_debate_topic()
    return render_template("pages/debate_matching.html", **_debate_view_context(topic_index=topic_index))


@main_bp.get("/app/modules/dau-truong-lap-luan/room-matching")
@student_required
def debate_room_matching():
    topic_index, _topic = allocate_debate_topic()
    return render_template("pages/debate_room_matching.html", **_debate_view_context(topic_index=topic_index))


@main_bp.get("/app/modules/dau-truong-lap-luan/room-battle")
@student_required
def debate_room_battle():
    topic_index = request.args.get("topic", 0)
    try:
        topic_index = int(topic_index)
    except (TypeError, ValueError):
        topic_index = 0
    return render_template(
        "pages/debate_room_battle.html",
        **_debate_view_context(topic_index=topic_index, topic=get_topic(topic_index)),
    )


@main_bp.get("/app/modules/dau-truong-lap-luan/vs")
@student_required
def debate_vs():
    topic_index = request.args.get("topic", 0)
    return render_template("pages/debate_vs.html", **_debate_view_context(topic_index=topic_index))


@main_bp.get("/app/modules/dau-truong-lap-luan/battle")
@student_required
def debate_battle():
    topic_index = request.args.get("topic", 0)
    try:
        topic_index = int(topic_index)
    except (TypeError, ValueError):
        topic_index = 0
    return render_template(
        "pages/debate_battle.html",
        **_debate_view_context(topic_index=topic_index, topic=get_topic(topic_index)),
    )


@main_bp.get("/app/modules/dau-truong-lap-luan/result")
@student_required
def debate_result_page():
    result = load_json('debate_results.json', {}).get(session.get('student_username'))
    if not result:
        return redirect(url_for("main.module_detail", slug="dau-truong-lap-luan"))
    return render_template("pages/debate_result_page.html", **_debate_view_context(result=result))


@main_bp.get("/app/modules/nhiem-vu/tasks/<task_id>")
@student_required
def assignment_work(task_id):
    module = get_module("nhiem-vu")
    task = get_task(task_id, active_only=True)
    if not task:
        return redirect(url_for("main.module_detail", slug="nhiem-vu"))
    username = session.get("student_username")
    return render_template(
        "pages/assignment_work.html",
        module=module,
        modules=STUDENT_NAV_MODULES,
        task=task,
        consent_accepted=has_consent(username, task["id"]),
    )


@main_bp.get("/app/modules/ban-do-lap-luan/maps/<map_id>")
@student_required
def argument_map_work(map_id):
    module = get_module("ban-do-lap-luan")
    argument_map = get_argument_package(map_id, active_only=True)
    if not argument_map:
        return redirect(url_for("main.module_detail", slug="ban-do-lap-luan"))
    return render_template(
        "pages/argument_map.html",
        module=module,
        modules=STUDENT_NAV_MODULES,
        argument_map={**argument_map, "buckets": ARGUMENT_BUCKETS},
    )


@main_bp.get("/app/modules/<slug>")
@student_required
def module_detail(slug):
    module = get_module(slug)
    if slug == CRITIC_ASSISTANT_SLUG:
        module = CRITIC_ASSISTANT_MODULE
    if module is None:
        abort(404)
    if slug == TEACHER_MODULE_SLUG:
        abort(404)
    if slug == CRITIC_ASSISTANT_SLUG:
        return render_template(
            "pages/critic_assistant.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            child_modules=CRITIC_ASSISTANT_CHILD_MODULES,
        )
    if slug == "chatbot-socratic":
        return render_template(
            "pages/socratic_chat.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            stages=SOCRATIC_STAGES,
            board_keys=BOARD_KEYS,
        )
    if slug == "con-nguoi-truoc-ai-sau":
        return render_template(
            "pages/human_first.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            questions=HUMAN_FIRST_QUESTIONS,
        )
    if slug == "nhat-ky-phan-tu-ai":
        username = session.get("student_username")
        return render_template(
            "pages/reflection_journal.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            questions=REFLECTION_QUESTIONS,
            entries=recent_reflections(username),
            student=get_student(username),
            avatar_error=request.args.get("avatar_error", ""),
            avatar_success=request.args.get("avatar_success", ""),
        )
    if slug == "tin-hay-khong-tin":
        return render_template(
            "pages/trust_calibration.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            item=get_trust_item(0),
            item_count=len(TRUST_ITEMS),
        )
    if slug == "so-sanh-ba-cau-tra-loi":
        packages = list_compare_packages(active_only=True)
        package_id = request.args.get("package")
        item = next((package for package in packages if package["id"] == package_id), None) if package_id else None
        return render_template(
            "pages/compare_answers.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            packages=packages,
            item=item,
        )
    if slug == "nhiem-vu":
        if request.args.get("task"):
            return redirect(url_for("main.assignment_work", task_id=request.args.get("task")))
        tasks = list_assignment_tasks(active_only=True)
        return render_template(
            "pages/assignments.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            tasks=tasks,
        )
    if slug == "ai-co-tinh-sai":
        return render_template(
            "pages/intentional_error.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            levels=ERROR_ITEMS,
            item=get_error_item(1),
        )
    if slug == "tham-tu-ai":
        detective_fields = list_detective_fields(active_only=True)
        field_key = request.args.get("field")
        if not field_key:
            return render_template(
                "pages/detective_fields.html",
                module=module,
                modules=STUDENT_NAV_MODULES,
                fields=detective_fields,
            )
        stations = list_detective_cases(active_only=True, field_key=field_key)
        station = get_detective_case(active_only=True, field_key=field_key)
        if not station:
            return redirect(url_for("main.module_detail", slug="tham-tu-ai"))
        return render_template(
            "pages/ai_detective.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            stations=stations,
            station=station,
            field_key=field_key,
        )
    if slug == "ban-do-lap-luan":
        if request.args.get("map"):
            return redirect(url_for("main.argument_map_work", map_id=request.args.get("map")))
        return render_template(
            "pages/argument_packages.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            packages=list_argument_packages(active_only=True),
        )
    if slug == "dau-truong-lap-luan":
        return render_template(
            "pages/debate_arena.html",
            **_debate_view_context(),
        )
    if slug == "prompt-phan-bien":
        return render_template(
            "pages/prompt_critic.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            scenarios=PROMPT_SCENARIOS,
            rubric=RUBRIC,
        )
    if slug == "ho-so-nang-luc":
        username = session.get("student_username")
        return render_template(
            "pages/skill_profile.html",
            module=module,
            modules=STUDENT_NAV_MODULES,
            profile=student_profile(username),
            activities=student_activities(username, limit=200),
            student=get_student(username),
            avatar_error=request.args.get("avatar_error", ""),
            avatar_success=request.args.get("avatar_success", ""),
        )
    return render_template("pages/module_detail.html", module=module, modules=STUDENT_NAV_MODULES)


@main_bp.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    selected_role = request.values.get("role", "student")
    if request.method == "POST":
        selected_role = request.form.get("role", "student")
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()

        if selected_role == "student":
            student = verify_student(username, password)
            if student:
                guest_username = session.get("student_username") if session.get("student_guest") else ""
                _merge_guest_student_data(student, guest_username)
                _set_student_session(student)
                return redirect(_login_destination("student"))

        if selected_role == "admin" and verify_admin(username, password):
            session.clear()
            session["role"] = "admin"
            session["admin_username"] = username
            return redirect(_login_destination("admin"))

        if selected_role == "teacher":
            teacher = verify_teacher(username, password)
            if teacher:
                session.clear()
                session["role"] = "teacher"
                session["teacher_username"] = teacher["username"]
                session["teacher_name"] = teacher["name"]
                return redirect(_login_destination("teacher"))

        error = "Tên đăng nhập, mật khẩu hoặc vai trò không đúng."
    return render_template("pages/login.html", error=error, selected_role=selected_role)


@main_bp.route("/student/register", methods=["GET", "POST"])
def student_register():
    error = ""
    if request.method == "POST":
        guest_username = session.get("student_username") if session.get("student_guest") else ""
        try:
            school = request.form.get('school', '').strip()
            class_name = request.form.get('class_name', '').strip()
            teacher_username = request.form.get('teacher_username', '')
            selected_teacher = get_teacher(teacher_username)
            if not school or not class_name or not selected_teacher or not selected_teacher.get('active'):
                raise ValueError('Cần nhập trường, lớp và chọn giáo viên đang hoạt động.')
            student = create_student(
                username=request.form.get("username"),
                password=request.form.get("password"),
                name=request.form.get("name"),
                school=school, class_name=class_name, teacher_username=teacher_username,
            )
        except ValueError as exc:
            error = str(exc)
        else:
            _merge_guest_student_data(student, guest_username)
            _set_student_session(student)
            return redirect(url_for("main.app_home"))
    return render_template("pages/student_register.html", error=error, teachers=list_teachers())


@main_bp.route("/student/login", methods=["GET", "POST"])
def student_login():
    return redirect(url_for("main.login", role="student", next=request.args.get("next", "")))


@main_bp.get("/student/logout")
def student_logout():
    session.clear()
    return redirect(url_for("main.login", role="student"))


@main_bp.post("/student/avatar")
@student_required
def student_avatar_upload():
    target_slug = _avatar_target_slug()
    avatar = request.files.get("avatar")
    if not avatar or not avatar.filename:
        return _avatar_error_redirect("Chọn một file ảnh trước khi lưu.", target_slug)

    if not _allowed_avatar(avatar.filename):
        return _avatar_error_redirect("Avatar chỉ nhận PNG, JPG, JPEG, GIF hoặc WEBP.", target_slug)

    username = session.get("student_username")
    original_name = secure_filename(avatar.filename)
    extension = original_name.rsplit(".", 1)[1].lower()
    safe_username = secure_filename(username) or "student"
    filename = f"{safe_username}.{extension}"
    upload_dir = os.path.join(current_app.config["DATA_DIR"], "uploads", "avatars")
    os.makedirs(upload_dir, exist_ok=True)
    avatar.save(os.path.join(upload_dir, filename))
    update_student_avatar(username, filename)
    record_student_activity(username, target_slug, "avatar")
    return _avatar_redirect("avatar_success", "Đã cập nhật avatar.", target_slug)


@main_bp.get("/uploads/avatars/<path:filename>")
def student_avatar_file(filename):
    upload_dir = os.path.join(current_app.config["DATA_DIR"], "uploads", "avatars")
    return send_from_directory(upload_dir, filename)


@main_bp.route("/teacher/login", methods=["GET", "POST"])
def teacher_login():
    return redirect(url_for("main.login", role="teacher", next=request.args.get("next", "")))


@main_bp.get("/teacher/logout")
def teacher_logout():
    session.clear()
    return redirect(url_for("main.login", role="teacher"))


@main_bp.get("/teacher")
@teacher_required
def teacher_dashboard():
    return teacher_page("overview")


@main_bp.get("/teacher/<page>")
@teacher_required
def teacher_page(page):
    if page not in TEACHER_PAGES:
        abort(404)
    username = session.get("teacher_username")
    config = debate_config()
    return render_template(
        "pages/teacher_dashboard.html",
        modules=MODULES,
        teacher_pages=TEACHER_PAGES,
        teacher_page=page,
        learning=learning_overview(username, request.args.get('period', 'week'), request.args.get('school', ''), request.args.get('class_name', '')),
        teacher=get_teacher(username),
        reports=reports_for_teacher(username),
        debate_config=config,
        criteria_to_text=criteria_to_text,
        compare_packages=[p for p in list_compare_packages() if p.get('teacher_username') == username],
        compare_submissions=[p for p in list_compare_submissions(limit=100000) if p.get('teacher_username') == username],
        teacher_content_submissions=[p for p in list_teacher_content_submissions(limit=100000) if p.get('teacher_username') == username],
        argument_packages=[p for p in list_argument_packages() if p.get('teacher_username') == username],
        argument_buckets=ARGUMENT_BUCKETS,
        pieces_to_text=pieces_to_text,
        detective_cases=[p for p in list_detective_cases() if p.get('teacher_username') == username],
        assignment_tasks=[p for p in list_assignment_tasks() if p.get('teacher_username') == username],
        assignment_submissions=[p for p in list_assignment_submissions(limit=100000) if p.get('teacher_username') == username],
        format_duration=format_duration,
    )


@main_bp.post("/teacher/debate/mode")
@teacher_required
def teacher_debate_mode():
    update_debate_mode(
        request.form.get("mode", "random"),
        fixed_topic_id=request.form.get("fixed_topic_id"),
    )
    return redirect(url_for("main.teacher_page", page="debate"))


@main_bp.post("/teacher/debate/topics")
@teacher_required
def teacher_debate_topic_save():
    try:
        upsert_debate_topic(request.form)
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("main.teacher_page", page="debate"))


@main_bp.post("/teacher/debate/topics/<topic_id>/delete")
@teacher_required
def teacher_debate_topic_delete(topic_id):
    try:
        delete_debate_topic(topic_id)
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("main.teacher_page", page="debate"))


@main_bp.post("/teacher/detective/cases")
@teacher_required
def teacher_detective_case_save():
    try:
        upsert_detective_case(request.form, get_teacher(session.get("teacher_username")))
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("main.teacher_page", page="detective"))


@main_bp.post("/teacher/detective/cases/<case_id>/delete")
@teacher_required
def teacher_detective_case_delete(case_id):
    delete_detective_case(case_id)
    return redirect(url_for("main.teacher_page", page="detective"))


@main_bp.post("/teacher/argument/packages")
@teacher_required
def teacher_argument_package_save():
    try:
        upsert_argument_package(request.form, get_teacher(session.get("teacher_username")))
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("main.teacher_page", page="argument"))


@main_bp.post("/teacher/argument/packages/<package_id>/delete")
@teacher_required
def teacher_argument_package_delete(package_id):
    delete_argument_package(package_id)
    return redirect(url_for("main.teacher_page", page="argument"))


@main_bp.post("/teacher/compare/packages")
@teacher_required
def teacher_compare_package_save():
    try:
        upsert_compare_package(request.form, get_teacher(session.get("teacher_username")))
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("main.teacher_page", page="compare"))


@main_bp.post("/teacher/compare/packages/<package_id>/delete")
@teacher_required
def teacher_compare_package_delete(package_id):
    try:
        delete_compare_package(package_id)
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("main.teacher_page", page="compare"))


@main_bp.post("/teacher/assignments/tasks")
@teacher_required
def teacher_assignment_task_save():
    try:
        upsert_task(request.form, get_teacher(session.get("teacher_username")))
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("main.teacher_page", page="assignments"))


@main_bp.post("/teacher/assignments/tasks/<task_id>/delete")
@teacher_required
def teacher_assignment_task_delete(task_id):
    try:
        delete_task(task_id)
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("main.teacher_page", page="assignments"))


@main_bp.post("/teacher/assignments/submissions/<submission_id>/review")
@teacher_required
def teacher_assignment_submission_review(submission_id):
    try:
        update_teacher_review(
            submission_id,
            score=request.form.get("teacher_score"),
            review=request.form.get("teacher_review"),
        )
    except ValueError as exc:
        flash(str(exc))
    return redirect(url_for("main.teacher_page", page="submissions"))


@main_bp.post("/teacher/compare/submissions/<submission_id>/review")
@teacher_required
def teacher_compare_submission_review(submission_id):
    try:
        update_compare_submission_review(
            submission_id,
            score=request.form.get("teacher_score"),
            review=request.form.get("teacher_review"),
        )
    except ValueError:
        abort(404)
    return redirect(request.form.get("next") or url_for("main.teacher_page", page="submissions"))


@main_bp.post("/teacher/content-submissions/<submission_id>/review")
@teacher_required
def teacher_content_submission_review(submission_id):
    try:
        update_teacher_content_review(
            submission_id,
            score=request.form.get("teacher_score"),
            review=request.form.get("teacher_review"),
        )
    except ValueError:
        abort(404)
    return redirect(url_for("main.teacher_page", page="submissions"))


@main_bp.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    return redirect(url_for("main.login", role="admin", next=request.args.get("next", "")))


@main_bp.get("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("main.login", role="admin"))


@main_bp.get("/admin")
@admin_required
def admin_dashboard():
    return render_template(
        "pages/admin_dashboard.html",
        teachers=list_teachers(),
        reports=list_reports(),
    )


@main_bp.post("/admin/teachers")
@admin_required
def admin_create_teacher():
    try:
        create_teacher(
            username=request.form.get("username"),
            password=request.form.get("password"),
            name=request.form.get("name"),
            email=request.form.get("email"),
        )
    except ValueError as exc:
        return render_template(
            "pages/admin_dashboard.html",
            teachers=list_teachers(),
            reports=list_reports(),
            error=str(exc),
        ), 400
    return redirect(url_for("main.admin_dashboard"))


@main_bp.post("/admin/teachers/<username>/toggle")
@admin_required
def admin_toggle_teacher(username):
    toggle_teacher(username)
    return redirect(url_for("main.admin_dashboard"))


@main_bp.post("/admin/reports")
@admin_required
def admin_send_report():
    try:
        send_report(
            teacher_username=request.form.get("teacher_username"),
            title=request.form.get("title"),
            body=request.form.get("body"),
        )
    except ValueError as exc:
        return render_template(
            "pages/admin_dashboard.html",
            teachers=list_teachers(),
            reports=list_reports(),
            error=str(exc),
        ), 400
    return redirect(url_for("main.admin_dashboard"))


@main_bp.get("/app/gemini")
@admin_required
def gemini_lab():
    return render_template("pages/gemini_lab.html")


@main_bp.get("/health")
def health():
    return jsonify(
        {
            "ok": True,
            "service": "AI Critical Thinking Lab",
            "gemini_keys_configured": len(current_app.config["GEMINI_API_KEYS"]),
            "gemini_model": current_app.config["GEMINI_MODEL"],
        }
    )


@main_bp.get("/api/gemini/status")
@admin_required
def gemini_status():
    try:
        status = GeminiClient.status_from_app_config(current_app.config)
    except GeminiClientError as exc:
        return jsonify(
            {
                "ok": False,
                "error": str(exc),
                "model": current_app.config["GEMINI_MODEL"],
                "total_keys": len(current_app.config["GEMINI_API_KEYS"]),
                "keys": [],
            }
        )
    return jsonify({"ok": True, **status})


@main_bp.post("/api/gemini/test")
@admin_required
def gemini_test():
    prompt = (request.json or {}).get("prompt", "").strip()
    if not prompt:
        return jsonify({"error": "Prompt is required."}), 400

    try:
        client = GeminiClient.from_app_config(current_app.config)
        result = client.generate_text(prompt)
    except GeminiClientError as exc:
        return jsonify({"error": str(exc)}), 502

    return jsonify(
        {
            "text": result.text,
            "model": result.model,
            "key_label": f"key_{result.key_index + 1}",
            "attempts": result.attempts,
        }
    )


@main_bp.post("/api/modules/socratic/message")
@student_required
def socratic_message():
    payload = request.json or {}
    messages = payload.get("messages") or []
    stage_index = payload.get("stage_index", 0)
    board = payload.get("board") or {}
    mode = normalize_socratic_mode(payload.get("mode"))

    if not messages or not str(messages[-1].get("content", "")).strip():
        return jsonify({"error": "Message is required."}), 400

    try:
        stage_index = int(stage_index)
    except (TypeError, ValueError):
        stage_index = 0

    prompt = build_socratic_prompt(messages=messages, stage_index=stage_index, board=board, mode=mode)
    try:
        client = GeminiClient.from_app_config(current_app.config)
        # Leave time for a second key when the first provider request stalls.
        result = client.generate_text(prompt, max_attempts=2, deadline_seconds=35, per_attempt_seconds=17)
        parsed = parse_socratic_response(result.text, stage_index)
    except GeminiClientError as exc:
        current_app.logger.warning("Socratic Gemini unavailable: %s", exc)
        return jsonify({"error": "AI chưa trả lời được trong thời gian chờ hoặc đang gặp lỗi. Em hãy thử gửi lại câu hỏi."}), 502
    except ValueError:
        parsed = fallback_socratic_response(stage_index)
        result = None

    record_student_activity(
        session.get("student_username"),
        "chatbot-socratic",
        "message",
        payload={"stage_index": stage_index, "board": board, "mode": mode},
    )
    return jsonify(
        {
            **parsed,
            "meta": {
                "model": result.model if result else current_app.config["GEMINI_MODEL"],
                "key_label": f"key_{result.key_index + 1}" if result else "fallback",
                "attempts": result.attempts if result else 0,
                "mode": mode,
                "mode_label": SOCRATIC_MODES[mode]["label"],
            },
        }
    )


@main_bp.post("/api/modules/human-first/ai-answer")
@student_required
def human_first_ai_answer():
    payload = request.json or {}
    question_id = payload.get("question_id")
    student_answer = str(payload.get("student_answer") or "").strip()
    confidence = payload.get("confidence", 50)

    if len(student_answer) < 12:
        return jsonify({"error": "Student answer is too short."}), 400

    try:
        confidence = int(confidence)
    except (TypeError, ValueError):
        confidence = 50
    confidence = min(max(confidence, 0), 100)

    question = get_human_first_question(question_id)
    prompt = build_ai_after_human_prompt(question, student_answer, confidence)

    try:
        client = GeminiClient.from_app_config(current_app.config)
        result = client.generate_text(prompt)
    except GeminiClientError as exc:
        return jsonify({"error": str(exc)}), 502

    record_student_activity(
        session.get("student_username"),
        "con-nguoi-truoc-ai-sau",
        "ai_answer",
        payload={"question_id": question_id, "confidence": confidence},
    )
    return jsonify(
        {
            "question": question,
            "ai_answer": result.text,
            "student_answer": student_answer,
            "confidence": confidence,
            "meta": {
                "model": result.model,
                "key_label": f"key_{result.key_index + 1}",
                "attempts": result.attempts,
            },
        }
    )


@main_bp.post("/api/modules/reflection")
@student_required
def reflection_save():
    payload = request.json or {}
    username = session.get("student_username")
    entry = save_reflection(payload, username)
    record_student_activity(username, payload.get("module"), "reflection", payload=entry)
    return jsonify({"ok": True, "entry": entry, "entries": recent_reflections(username)})


@main_bp.post("/api/modules/reflection/draft")
@student_required
def reflection_draft():
    payload = request.json or {}
    messages = payload.get("messages") or []
    board = payload.get("board") or {}
    mode = normalize_socratic_mode(payload.get("mode"))

    draft = fallback_reflection_draft(messages, board, mode)
    meta = {"model": "fallback", "key_label": "fallback", "source": "fallback"}

    try:
        client = GeminiClient.from_app_config(current_app.config)
        result = client.generate_text(build_reflection_draft_prompt(messages, board, mode))
        draft = parse_reflection_draft(result.text)
        meta = {
            "model": result.model,
            "key_label": f"key_{result.key_index + 1}",
            "source": "gemini",
        }
    except (GeminiClientError, ValueError):
        pass

    record_student_activity(
        session.get("student_username"),
        "nhat-ky-phan-tu-ai",
        "draft",
        payload={"source_module": "chatbot-socratic", "mode": mode},
    )
    return jsonify({"ok": True, "draft": draft, "meta": meta})


@main_bp.post("/api/modules/assignments/consent")
@student_required
def assignment_consent():
    payload = request.json or {}
    task = get_task(payload.get("task_id"), active_only=True)
    if not task:
        return jsonify({"error": "Không tìm thấy nhiệm vụ."}), 404
    accept_consent(session.get("student_username"), task["id"])
    return jsonify({"ok": True})


@main_bp.post("/api/modules/assignments/start")
@student_required
def assignment_start():
    payload = request.json or {}
    task = get_task(payload.get("task_id"), active_only=True)
    if not task:
        return jsonify({"error": "Không tìm thấy nhiệm vụ."}), 404
    username = session.get("student_username")
    if not has_consent(username, task["id"]):
        return jsonify({"error": "Bạn cần chấp nhận điều khoản giám sát trước khi làm bài."}), 403
    attempt = start_attempt(get_student(username), task)
    record_student_activity(username, "nhiem-vu", "start", payload={"task_id": task["id"], "attempt_id": attempt["id"]})
    return jsonify({"ok": True, "attempt": attempt})


@main_bp.post("/api/modules/assignments/chat")
@student_required
def assignment_chat():
    payload = request.json or {}
    task = get_task(payload.get("task_id"), active_only=True)
    attempt_id = str(payload.get("attempt_id") or "").strip()
    question = str(payload.get("message") or "").strip()
    messages = payload.get("messages") or []
    if not task:
        return jsonify({"error": "Không tìm thấy nhiệm vụ."}), 404
    if not attempt_id:
        return jsonify({"error": "Thiếu phiên làm bài."}), 400
    if not question:
        return jsonify({"error": "Nhập câu hỏi trước khi gửi."}), 400

    try:
        attempt = owned_attempt(attempt_id, session['student_username'], task['id'])
        append_chat(attempt_id, "student", question)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404

    answer = fallback_assignment_chat(task, question)
    meta = {"model": "fallback", "key_label": "fallback"}
    try:
        client = GeminiClient.from_app_config(current_app.config)
        messages = attempt.get('chat', [])[-12:]
        if not messages or messages[-1].get('content') != question or messages[-1].get('role') == 'assistant':
            messages.append({'role': 'student', 'content': question})
        result = client.generate_text(build_assignment_chat_prompt(task, messages), deadline_seconds=35)
        answer = result.text
        meta = {"model": result.model, "key_label": f"key_{result.key_index + 1}", "attempts": result.attempts}
    except GeminiClientError as exc:
        current_app.logger.warning("Assignment chat Gemini unavailable: %s", exc)

    answer = clean_ai_text(answer)
    append_chat(attempt_id, "assistant", answer)
    record_student_activity(
        session.get("student_username"),
        "nhiem-vu",
        "assignment_chat",
        payload={"task_id": task["id"], "attempt_id": attempt_id},
    )
    return jsonify({"ok": True, "answer": answer, "meta": meta, "ai_available": meta['model'] != 'fallback'})


@main_bp.post("/api/modules/assignments/submit")
@student_required
def assignment_submit():
    payload = request.json or {}
    task = get_task(payload.get("task_id"), active_only=True)
    attempt_id = str(payload.get("attempt_id") or "").strip()
    answer = str(payload.get("answer") or "").strip()
    chat_log = payload.get("chat") or []
    if not task:
        return jsonify({"error": "Không tìm thấy nhiệm vụ."}), 404
    if not has_consent(session.get("student_username"), task["id"]):
        return jsonify({"error": "Bạn cần chấp nhận điều khoản giám sát trước khi nộp bài."}), 403
    if len(answer) < 20:
        return jsonify({"error": "Bài làm cần dài hơn một chút trước khi nộp."}), 400
    word_range = re.search(r"(\d+)\s*[-–—]\s*(\d+)\s+từ\b", task.get("prompt", ""), re.IGNORECASE)
    if word_range:
        minimum, maximum = map(int, word_range.groups())
        if not minimum <= len(answer.split()) <= maximum:
            return jsonify(error=f"Bài làm cần từ {minimum} đến {maximum} từ."), 400
    try:
        attempt = owned_attempt(attempt_id, session['student_username'], task['id'])
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    chat_log = attempt.get('chat', [])

    duration_label = format_duration(payload.get("duration_seconds"))
    ai_review = fallback_assignment_review(task, answer, chat_log, duration_label)
    ai_meta = {"model": "fallback", "key_label": "fallback"}
    try:
        client = GeminiClient.from_app_config(current_app.config)
        result = client.generate_text(build_assignment_review_prompt(task, answer, chat_log, duration_label), deadline_seconds=35)
        ai_review = result.text
        ai_meta = {"model": result.model, "key_label": f"key_{result.key_index + 1}", "attempts": result.attempts}
    except GeminiClientError:
        pass

    ai_review = clean_ai_text(ai_review)
    submission = save_assignment_submission(
        get_student(session.get("student_username")),
        task,
        attempt_id,
        answer,
        ai_review,
        ai_meta,
    )
    record_student_activity(
        session.get("student_username"),
        "nhiem-vu",
        "submit",
        payload={"task_id": task["id"], "submission_id": submission["id"]},
    )
    return jsonify({"ok": True, "submission": submission})


@main_bp.get("/api/modules/trust/item")
@student_required
def trust_item():
    index = request.args.get("index", 0)
    try:
        index = int(index)
    except (TypeError, ValueError):
        index = 0
    item = get_trust_item(index)
    return jsonify(
        {
            "item": public_trust_item(item),
            "index": index % len(TRUST_ITEMS),
            "total": len(TRUST_ITEMS),
        }
    )


@main_bp.post("/api/modules/trust/score")
@student_required
def trust_score():
    payload = request.json or {}
    item_id = payload.get("item_id")
    item = next((entry for entry in TRUST_ITEMS if entry["id"] == item_id), TRUST_ITEMS[0])
    initial = payload.get("initial", 50)
    revised = payload.get("revised", 50)
    score = score_trust(initial, revised, item["ground_truth"])
    record_student_activity(session.get("student_username"), "tin-hay-khong-tin", "score", score=score)
    return jsonify({"item": item, "score": score})


@main_bp.post("/api/modules/compare/score")
@student_required
def compare_score():
    payload = request.json or {}
    item = get_compare_package(payload.get("package_id"))
    if not item:
        return jsonify({"error": "Chưa có gói bài để nộp."}), 404
    selected = str(payload.get("selected") or "").strip().upper()
    criteria = str(payload.get("criteria") or "").strip()
    synthesis = str(payload.get("synthesis") or "").strip()
    if selected not in {"A", "B", "C"}:
        return jsonify({"error": "Em cần chọn một câu trả lời AI để đánh giá."}), 400
    if len(criteria) < 20:
        return jsonify({"error": "Lý do chọn cần rõ hơn, tối thiểu 20 ký tự."}), 400
    if len(synthesis) < 30:
        return jsonify({"error": "Câu trả lời viết lại cần tối thiểu 30 ký tự."}), 400
    correct = selected == item["best"]
    result = evaluate_compare(item, selected, criteria, synthesis)
    final_score = result['score']
    student = get_student(session.get("student_username"))
    submission = save_compare_submission(
        student,
        item,
        selected,
        criteria,
        synthesis,
        final_score,
        correct,
        result=result,
    )
    record_student_activity(
        session.get("student_username"),
        "so-sanh-ba-cau-tra-loi",
        "score",
        score=None if result.get('provisional') else final_score,
        payload={
            "package_id": item["id"],
            "package_title": item["title"],
            "submission_id": submission["id"] if submission else "",
            "selected": selected,
        },
    )
    return jsonify(result)


@main_bp.get("/api/modules/error/item")
@student_required
def error_item():
    level = request.args.get("level", 1)
    try:
        level = int(level)
    except (TypeError, ValueError):
        level = 1
    return jsonify({"item": public_error_item(get_error_item(level))})


@main_bp.post("/api/modules/error/score")
@student_required
def error_score():
    payload = request.json or {}
    item = get_error_item(payload.get("level", 1))
    chosen_type = str(payload.get("error_type") or "").strip()
    explanation = str(payload.get("explanation") or "").strip()
    rewrite = str(payload.get("rewrite") or "").strip()
    evidence = str(payload.get("evidence") or "").strip()
    suspicious = str(payload.get("suspicious_text") or "").strip().lower()

    result = evaluate_detection({**item, 'text': item['ai_answer'], 'task': item['question'], 'rewrite': item['corrected_answer']},
                                suspicious, chosen_type, explanation, evidence, rewrite)
    record_student_activity(session.get('student_username'), 'ai-co-tinh-sai', 'score', score=None if result['provisional'] else result['score'])
    return jsonify(result)


@main_bp.get("/api/modules/detective/station")
@student_required
def detective_station():
    code = request.args.get("code")
    field_key = request.args.get("field")
    station = get_detective_case(code or "A", active_only=True, field_key=field_key)
    if not station:
        return jsonify({"error": "Chưa có vụ án đang mở."}), 404
    if code and str(station.get("code", "")).upper() != str(code).strip().upper():
        return jsonify({"error": "Không tìm thấy vụ án trong lĩnh vực này."}), 404
    return jsonify({"station": public_detective_case(station)})


@main_bp.post("/api/modules/detective/score")
@student_required
def detective_score():
    payload = request.json or {}
    field_key = payload.get("field")
    code = str(payload.get("code") or "").strip().upper()
    case = get_detective_case(code or "A", active_only=True, field_key=field_key)
    if not case:
        return jsonify({"error": "Chưa có vụ án đang mở."}), 404
    if code and str(case.get("code", "")).upper() != code:
        return jsonify({"error": "Không tìm thấy vụ án trong lĩnh vực này."}), 404
    required_fields = {
        "suspicious_text": "Em cần chọn hoặc nhập đoạn đáng nghi.",
        "error_type": "Em cần chọn loại lỗi.",
        "explanation": "Em cần giải thích vì sao đáng nghi.",
        "evidence": "Em cần nhập nguồn hoặc bằng chứng kiểm chứng.",
        "rewrite": "Em cần viết lại câu trả lời chính xác hơn.",
    }
    for key, message in required_fields.items():
        if not str(payload.get(key) or "").strip():
            return jsonify({"error": message}), 400
    result = score_detective_case(
        code=payload.get("code", "A"),
        suspicious_text=payload.get("suspicious_text", ""),
        error_type=payload.get("error_type", ""),
        explanation=payload.get("explanation", ""),
        evidence=payload.get("evidence", ""),
        rewrite=payload.get("rewrite", ""),
        field_key=field_key,
    )
    submission = save_detective_submission(
        get_student(session.get("student_username")),
        case,
        payload,
        result,
    )
    record_student_activity(session.get("student_username"), "tham-tu-ai", "score", score=None if result.get('provisional') else result.get("score"))
    result["submission_id"] = submission["id"] if submission else ""
    return jsonify(result)


@main_bp.get("/api/modules/argument-map")
@student_required
def argument_map_item():
    package = get_argument_package(active_only=True)
    if not package:
        return jsonify(error='Chưa có bản đồ đang mở.'), 404
    public = {key: package.get(key) for key in ('id', 'title', 'question', 'source_text', 'source_reference')}
    public['buckets'] = ARGUMENT_BUCKETS
    public['pieces'] = [{'id': p['id'], 'text': p['text']} for p in package['pieces']]
    return jsonify(argument_map=public)


@main_bp.post("/api/modules/argument-map/score")
@student_required
def argument_map_score():
    payload = request.json or {}
    package = get_argument_package(payload.get("map_id"), active_only=True)
    if not package:
        return jsonify({"error": "Chưa có gói bản đồ đang mở."}), 404
    placements = payload.get("placements") or {}
    if not isinstance(placements, dict) or any(not isinstance(v, str) for v in placements.values()):
        return jsonify(error='Vị trí các mảnh không hợp lệ.'), 400
    result = score_argument_package(package.get("id"), placements)
    submission = save_argument_submission(
        get_student(session.get("student_username")),
        package,
        placements,
        result,
    )
    record_student_activity(session.get("student_username"), "ban-do-lap-luan", "score", score=result.get("score"))
    result["submission_id"] = submission["id"] if submission else ""
    return jsonify(result)


@main_bp.get("/api/modules/debate/topic")
@student_required
def debate_topic():
    config = debate_config()
    topic = get_topic(request.args.get("index", 0))
    return jsonify({"topic": topic, "total": len(config["topics"])})


@main_bp.post("/api/modules/debate/judge")
@student_required
def debate_judge():
    payload = request.json or {}
    topic = get_topic(payload.get("topic_index", 0))
    player_argument = str(payload.get("player_argument") or "").strip()
    opponent_argument = str(payload.get("opponent_argument") or "").strip()
    mode = str(payload.get("mode") or "solo").strip()

    if len(player_argument) < 20:
        return jsonify({"error": "Lập luận cần dài hơn một chút trước khi chấm."}), 400

    result = judge_debate(
        topic=topic,
        player_argument=player_argument,
        opponent_argument=opponent_argument,
        mode=mode,
    )
    current_points = int(session.get("debate_rank_points", 180) or 180)
    previous_rank = get_rank(current_points)
    if result["winner"] == "opponent" and current_points < 200:
        result["rank_delta"] = 0
    new_points = max(0, current_points + result["rank_delta"])
    session["debate_rank_points"] = new_points
    result["previous_rank"] = previous_rank
    result["previous_rank_points"] = current_points
    result["rank"] = get_rank(new_points)
    result["rank_points"] = new_points
    result["result_url"] = url_for("main.debate_result_page")
    update_json('debate_results.json', {}, lambda data: data.update({session['student_username']: result}))
    session.pop('last_debate_result', None)
    record_student_activity(session.get("student_username"), "dau-truong-lap-luan", "score", score=None if result.get('provisional') else result["player"]["total"])
    return jsonify(result)


@main_bp.post("/api/modules/prompt/score")
@student_required
def prompt_score():
    payload = request.json or {}
    prompt = str(payload.get("prompt") or "").strip()
    if len(prompt) < 12:
        return jsonify({"error": "Prompt is too short."}), 400
    scenario_id = str(payload.get('scenario_id') or '')
    if scenario_id and not any(s['id'] == scenario_id for s in PROMPT_SCENARIOS):
        return jsonify(error='Tình huống không hợp lệ.'), 400
    result = score_prompt(prompt, scenario_id=scenario_id)
    result.setdefault('feedback', result.get('suggestion', ''))
    record_student_activity(session.get("student_username"), "prompt-phan-bien", "score", score=None if result.get('provisional') else result.get("score"))
    return jsonify(result)


@main_bp.get("/api/modules/profile")
@student_required
def profile_data():
    username = session.get("student_username")
    return jsonify(
        {
            "profile": student_profile(username),
            "activities": student_activities(username, limit=200),
        }
    )


@main_bp.get("/api/teacher/overview")
@teacher_required
def teacher_overview_api():
    return jsonify({'overview': learning_overview(session['teacher_username'], request.args.get('period', 'week'), request.args.get('school', ''), request.args.get('class_name', ''))})


@main_bp.route('/app/learning-profile', methods=['GET', 'POST'])
@student_required
def learning_profile():
    student = get_student(session['student_username'])
    error, saved = '', False
    if request.method == 'POST':
        try:
            if request.form.get('action') == 'class':
                student = update_student_class(student['username'], request.form.get('school'), request.form.get('class_name'), request.form.get('teacher_username'))
            else:
                save_self_assessment(student, request.form)
            saved = True
        except ValueError as exc:
            error = str(exc)
    return render_template('pages/learning_profile.html', student=student, teachers=list_teachers(), questions=SELF_ASSESSMENT, error=error, saved=saved)


@main_bp.post('/api/chatbot/rating')
@student_required
def chatbot_rating():
    payload = request.json or {}
    module = str(payload.get('module') or '')
    if module not in {'nhiem-vu', 'chatbot-socratic'}:
        return jsonify(error='Mô-đun không phù hợp.'), 400
    try:
        save_chatbot_rating(get_student(session['student_username']), module, payload.get('rating'), payload.get('comment'))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(ok=True)


@main_bp.get('/api/modules/detective/solution/<submission_id>')
@student_required
def detective_solution(submission_id):
    rows = list_teacher_content_submissions(limit=100000)
    row = next((r for r in rows if r.get('id') == submission_id and r.get('student_username') == session['student_username'] and r.get('kind') == 'detective'), None)
    if not row:
        abort(404)
    return jsonify(suspicious_text=row.get('expected_suspicious_text', ''), error_type=row.get('expected_error_type', ''),
                   evidence=row.get('expected_evidence', ''), rewrite=row.get('expected_rewrite', ''))
