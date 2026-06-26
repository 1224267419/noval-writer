# -*- coding: utf-8 -*-
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
TARGET_DATE = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("AUTO_WRITER_DATE", datetime.now().strftime("%Y-%m-%d"))
ROOT_DIR = SCRIPT_DIR / f"选题库-{TARGET_DATE}"

if not ROOT_DIR.exists():
    print(f"目录不存在: {ROOT_DIR}")
    raise SystemExit(1)

MAX_WORKERS = 1
MAX_RETRIES = 2
MAX_ROUNDS = 3
RETRY_DELAY_SECONDS = 10
MIN_COMPLETE_CHARS = 15000
PROGRESS_BAR_WIDTH = 30

DISALLOWED_TOOLS = (
    "Write",
    "Edit",
    "MultiEdit",
    "Bash",
    "PowerShell",
    "Read",
    "Glob",
    "Grep",
    "LS",
    "TodoWrite",
    "Skill",
    "WebSearch",
    "WebFetch",
    "Agent",
    "Task",
    "TaskOutput",
    "TaskStop",
    "SendMessage",
)

CLAUDE_CMD = [
    r"C:\Users\admin\AppData\Local\Microsoft\WinGet\Links\claude.exe",
    "-p",
    "--disallowedTools",
    ",".join(DISALLOWED_TOOLS),
    "--output-format",
    "text",
]

SYSTEM_PROMPT = """你是一名中文小说作者。
请严格根据我提供的大纲，直接输出小说正文。
【绝对禁止事项】
- 不要解释，不要分析，不要复述大纲，不要说"下面开始创作"
- 不要输出任何总结语、收尾语、创作心得，例如"这部小说已经全部写完""全文已完结""以上是全部内容"等
- 不要在文末添加任何非正文的评论、说明或回顾
【格式要求】
- 直接输出可阅读的小说正文，使用中文
- 分章节写作时，每个章节名必须单独一行使用 Markdown 一级标题格式：# 第1章 章节名
- 不要输出裸数字章节名，也不要把"第1章 章节名"写成普通正文行
- 最后一章的正文结束后立即停止输出，不要添加任何附录或总结"""

ERROR_MARKERS = (
    "API Error:",
    "No available accounts",
    "Traceback (most recent call last):",
    "Failed to authenticate",
    "No active subscription",
    "Request rejected",
    "rate limit",
    "429",
    "余额不足",
)

NON_DRAFT_MARKERS = (
    "Async agent launched",
    "TaskOutput",
    "TaskStop",
    "TodoWrite",
    "Use SendMessage",
    "Do NOT Read",
    "tool_use_id",
    "toolUseResult",
    "tool_uses:",
    "Execution error",
    "Write tool",
    "Bash tool",
    '"type":"tool_use"',
    '"name":"Agent"',
    '"name": "Agent"',
    '"name":"TaskOutput"',
    '"name": "TaskOutput"',
    '"name":"TaskStop"',
    '"name": "TaskStop"',
    '"name":"TodoWrite"',
    '"name": "TodoWrite"',
    '"name":"Write"',
    '"name": "Write"',
    '"name":"Bash"',
    '"name": "Bash"',
    '"name":"PowerShell"',
    '"name": "PowerShell"',
    "output_file:",
    "agentId:",
    "已启动三个并行写作任务",
)

CHAPTER_HEADING_RE = re.compile(r"^\s*#{1,6}\s*第\s*[0-9一二三四五六七八九十百零〇两]+\s*章", re.MULTILINE)

STATUS_LABELS = {
    "queued": "待处理",
    "running": "写作中",
    "retrying": "重试中",
    "completed": "已完成",
    "failed": "失败",
    "skipped": "已跳过",
    "promoted": "已转正",
}


class FatalClaudeError(RuntimeError):
    """Stops the writer when Claude account/API state is not recoverable locally."""


def find_marker(text: str, markers):
    lowered = text.lower()
    for marker in markers:
        if marker.lower() in lowered:
            return marker
    return ""


def has_error_marker(text: str):
    return bool(find_marker(text, ERROR_MARKERS))


def has_non_draft_marker(text: str):
    return bool(find_marker(text, NON_DRAFT_MARKERS))


class ProgressTracker:
    def __init__(self, folders, round_no: int):
        self.lock = threading.Lock()
        self.round_no = round_no
        self.order = [folder.name for folder in folders]
        self.tasks = {
            folder.name: {
                "status": "queued",
                "attempt": 0,
                "chars": 0,
                "message": "等待开始",
            }
            for folder in folders
        }
        self.last_render = ""

    def update(self, folder_name: str, **changes):
        with self.lock:
            self.tasks[folder_name].update(changes)

    def render(self):
        with self.lock:
            tasks = {name: data.copy() for name, data in self.tasks.items()}
            round_no = self.round_no

        total = len(tasks)
        counts = {status: 0 for status in STATUS_LABELS}
        for data in tasks.values():
            counts[data["status"]] = counts.get(data["status"], 0) + 1

        done = counts["completed"] + counts["skipped"] + counts["promoted"]
        filled = int(PROGRESS_BAR_WIDTH * done / total) if total else PROGRESS_BAR_WIDTH
        bar = "#" * filled + "-" * (PROGRESS_BAR_WIDTH - filled)

        lines = [
            f"第 {round_no} 轮写作进度",
            f"[{bar}] {done}/{total}",
            (
                f"总数:{total}  已完成:{counts['completed']}  已转正:{counts['promoted']}  "
                f"已跳过:{counts['skipped']}  写作中:{counts['running']}  重试中:{counts['retrying']}  "
                f"待处理:{counts['queued']}  失败:{counts['failed']}"
            ),
            "",
            "任务状态：",
        ]

        for name in self.order:
            data = tasks[name]
            status_label = STATUS_LABELS.get(data["status"], data["status"])
            attempt_text = f"第{data['attempt']}次" if data["attempt"] else "--"
            char_text = f"{data['chars']}字" if data["chars"] else "--"
            lines.append(f"- {name} | {status_label} | {attempt_text} | {char_text} | {data['message']}")

        panel = "\n".join(lines)
        print("\033[2J\033[H" + panel, flush=True)
        self.last_render = panel

    def finalize(self):
        self.render()
        with self.lock:
            failed = [
                (name, data["message"])
                for name, data in self.tasks.items()
                if data["status"] == "failed"
            ]
            summary = {name: data["status"] for name, data in self.tasks.items()}
        return failed, summary


def find_outline_folders(root_dir: Path):
    result = []

    for sub in root_dir.iterdir():
        if not sub.is_dir():
            continue

        outline_file = sub / "大纲.md"
        if outline_file.exists():
            result.append((sub, outline_file))

    result.sort(key=lambda item: item[0].name)
    return result


def summarize_text(text: str, limit: int = 500):
    text = text.strip()
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...(已截断)..."


def summarize_reason(reason: str, limit: int = 60):
    compact = " ".join(reason.strip().split())
    if len(compact) <= limit:
        return compact
    return compact[:limit] + "..."


def format_duration(seconds: float):
    seconds = max(0, int(round(seconds)))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)

    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def normalize_chapter_headings(content: str):
    chapter_start = CHAPTER_HEADING_RE.search(content)
    if chapter_start:
        content = content[chapter_start.start():]

    lines = []
    chapter_pattern = re.compile(r"^\s*(?:#{1,6}\s*)?(第\s*[0-9一二三四五六七八九十百零〇两]+\s*章\s+[^\n#]+?)\s*$")

    for line in content.splitlines():
        match = chapter_pattern.match(line)
        if match:
            lines.append(f"## {match.group(1).strip()}")
        else:
            lines.append(line)

    return "\n".join(lines).strip() + "\n"


def validate_content(content: str):
    content = content.strip()

    if not content:
        return False, "Claude 没有返回内容"

    error_marker = find_marker(content, ERROR_MARKERS)
    if error_marker:
        return False, f"返回内容是错误信息: {error_marker}"

    non_draft_marker = find_marker(content, NON_DRAFT_MARKERS)
    if non_draft_marker:
        return False, f"返回内容包含工具/子任务痕迹: {non_draft_marker}"

    chapter_match = CHAPTER_HEADING_RE.search(content)
    if chapter_match:
        content = content[chapter_match.start():].strip()
    else:
        return False, "返回内容没有检测到章节标题"

    if len(content) < MIN_COMPLETE_CHARS:
        return False, f"正文疑似未写完，当前仅 {len(content)} 字，低于 {MIN_COMPLETE_CHARS} 字"

    return True, f"字数 {len(content)}"


def is_complete_output(content: str):
    ok, _ = validate_content(content)
    return ok


def is_draftable_content(content: str):
    content = content.strip()
    if not content:
        return False
    if has_error_marker(content) or has_non_draft_marker(content):
        return False
    return CHAPTER_HEADING_RE.search(content) is not None


def build_prompt(title: str, outline_text: str, existing_content: str = ""):
    if existing_content.strip():
        import re as _re
        chapter_count = len(_re.findall(r'第\s*[0-9一二三四五六七八九十百零〇两]+\s*章', existing_content))
        outline_chapter_count = len(_re.findall(r'第\s*[0-9一二三四五六七八九十百零〇两]+\s*章', outline_text))
        if chapter_count >= outline_chapter_count and outline_chapter_count > 0:
            expansion_hint = f"\n注意：已写正文中已有{chapter_count}章，大纲规划{outline_chapter_count}章，章节结构已完整。当前字数不足，请对每章进行扩写——增加细节描写、对话、场景和心理活动，使每章更加丰满，但不要新增章节，不要输出总结语。"
        else:
            expansion_hint = ""
        return f"""{SYSTEM_PROMPT}

小说标题：{title}

以下是小说大纲：
{outline_text}

以下是已经写好的正文，请严格承接已有内容继续往后写，不要重写开头，不要重复已有段落，直接从上文最后情节续写到完整完结。{expansion_hint}

已写正文：
{existing_content}

请直接续写剩余正文，直到完整完结。不要输出任何总结语或收尾语。
"""

    return f"""{SYSTEM_PROMPT}

小说标题：{title}

以下是小说大纲：
{outline_text}

请直接开始写小说正文。
"""


def load_existing_draft(output_file: Path, draft_output_file: Path):
    if output_file.exists():
        content = output_file.read_text(encoding="utf-8", errors="ignore").strip()
        if is_draftable_content(content):
            return content, "正文.md"

    if draft_output_file.exists():
        content = draft_output_file.read_text(encoding="utf-8", errors="ignore").strip()
        if is_draftable_content(content):
            return content, "正文-未完成.md"

    return "", ""


def promote_draft_if_complete(output_file: Path, draft_output_file: Path):
    if not draft_output_file.exists():
        return False, 0

    draft_content = draft_output_file.read_text(encoding="utf-8", errors="ignore")
    if not is_complete_output(draft_content):
        return False, len(draft_content.strip())

    normalized_draft = normalize_chapter_headings(draft_content)
    output_file.write_text(normalized_draft, encoding="utf-8")
    draft_output_file.unlink()
    return True, len(normalized_draft.strip())


def merge_content(existing_content: str, new_content: str):
    existing_content = existing_content.strip()
    new_content = new_content.strip()

    if not existing_content:
        return normalize_chapter_headings(new_content) if new_content else ""
    if not new_content:
        return normalize_chapter_headings(existing_content) if existing_content else ""

    normalized_existing = normalize_chapter_headings(existing_content).strip()
    normalized_new = normalize_chapter_headings(new_content).strip()

    if normalized_new in normalized_existing:
        return normalized_existing + "\n"

    overlap_limit = min(len(normalized_existing), len(normalized_new), 2000)
    overlap = 0
    for size in range(overlap_limit, 0, -1):
        if normalized_existing[-size:] == normalized_new[:size]:
            overlap = size
            break

    merged = normalized_existing + "\n\n" + normalized_new[overlap:].lstrip()
    return merged.strip() + "\n"


def run_claude_once(prompt: str):
    result = subprocess.run(
        CLAUDE_CMD,
        input=prompt,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="ignore",
        shell=False,
    )

    stdout = result.stdout.strip()
    stderr = result.stderr.strip()

    if result.returncode != 0:
        detail = summarize_text(stderr or stdout) or "未知错误"
        if has_error_marker(detail):
            raise FatalClaudeError(f"Claude API/账号错误，已停止: {detail}")
        return False, f"returncode={result.returncode}\n{detail}", ""

    ok, reason = validate_content(stdout)
    if not ok:
        preview = summarize_text(stdout)
        if has_error_marker(stdout):
            raise FatalClaudeError(reason)
        if preview:
            return False, f"{reason}\nstdout:\n{preview}", stdout if is_draftable_content(stdout) else ""
        return False, reason, ""

    return True, reason, stdout


def complete_with_retries(folder: Path, outline_text: str, output_file: Path, draft_output_file: Path, tracker: ProgressTracker):
    existing_content, existing_source = load_existing_draft(output_file, draft_output_file)
    if existing_content:
        tracker.update(
            folder.name,
            status="running",
            chars=len(existing_content),
            message=f"基于 {existing_source} 继续补完",
        )
        tracker.render()

    best_content = normalize_chapter_headings(existing_content) if existing_content else ""
    best_length = len(best_content)
    if is_complete_output(best_content):
        output_file.write_text(best_content, encoding="utf-8")
        if draft_output_file.exists():
            draft_output_file.unlink()
        tracker.update(folder.name, status="promoted", chars=best_length, message="未完成稿已达标并转正")
        tracker.render()
        return True

    total_attempts = 1 + MAX_RETRIES
    last_error = "未知错误"

    for attempt in range(1, total_attempts + 1):
        tracker.update(folder.name, status="running", attempt=attempt, chars=best_length, message="正在调用 Claude")
        tracker.render()

        prompt = build_prompt(folder.name, outline_text, best_content)
        try:
            ok, reason, content = run_claude_once(prompt)
        except FatalClaudeError as error:
            tracker.update(folder.name, status="failed", attempt=attempt, chars=best_length, message=summarize_reason(str(error)))
            tracker.render()
            raise

        merged_content = merge_content(best_content, content) if is_draftable_content(content) else ""

        if merged_content and len(merged_content) > best_length:
            best_content = merged_content
            best_length = len(best_content)
            draft_output_file.write_text(best_content, encoding="utf-8")
            tracker.update(folder.name, attempt=attempt, chars=best_length, message="已更新未完成稿")
            tracker.render()

        if is_complete_output(best_content):
            output_file.write_text(best_content, encoding="utf-8")
            if draft_output_file.exists():
                draft_output_file.unlink()
            tracker.update(folder.name, status="completed", attempt=attempt, chars=best_length, message="正文已补完")
            tracker.render()
            return True

        last_error = reason
        if attempt < total_attempts:
            delay = RETRY_DELAY_SECONDS * attempt
            tracker.update(
                folder.name,
                status="retrying",
                attempt=attempt,
                chars=best_length,
                message=f"{summarize_reason(reason)}；{delay}秒后重试",
            )
            tracker.render()
            time.sleep(delay)

    tracker.update(
        folder.name,
        status="failed",
        attempt=total_attempts,
        chars=best_length,
        message=summarize_reason(last_error),
    )
    tracker.render()
    return False


def has_completed_output(folder: Path):
    output_file = folder / "正文.md"
    draft_output_file = folder / "正文-未完成.md"

    promoted, _ = promote_draft_if_complete(output_file, draft_output_file)
    if promoted:
        return True

    if not output_file.exists():
        return False

    content = output_file.read_text(encoding="utf-8", errors="ignore")
    return is_complete_output(content)


def has_pending_outputs(root_dir: Path):
    return any(not has_completed_output(folder) for folder, _ in find_outline_folders(root_dir))


def find_pending_tasks(root_dir: Path):
    tasks = []
    for folder, outline_file in find_outline_folders(root_dir):
        if not has_completed_output(folder):
            tasks.append((folder, outline_file))
    return tasks


def process_folder(folder: Path, outline_file: Path, tracker: ProgressTracker):
    output_file = folder / "正文.md"
    draft_output_file = folder / "正文-未完成.md"

    tracker.update(folder.name, status="running", message="准备检查现有稿件")
    tracker.render()

    promoted, char_count = promote_draft_if_complete(output_file, draft_output_file)
    if promoted:
        tracker.update(folder.name, status="promoted", chars=char_count, message="未完成稿已转为正文")
        tracker.render()
        return True

    if has_completed_output(folder):
        char_count = len(output_file.read_text(encoding="utf-8", errors="ignore").strip())
        tracker.update(folder.name, status="skipped", chars=char_count, message="正文已存在且达标")
        tracker.render()
        return True

    outline_text = outline_file.read_text(encoding="utf-8")
    return complete_with_retries(folder, outline_text, output_file, draft_output_file, tracker)


def snapshot_progress(tasks):
    progress = {}
    for folder, _ in tasks:
        output_file = folder / "正文.md"
        draft_output_file = folder / "正文-未完成.md"
        existing_content, _ = load_existing_draft(output_file, draft_output_file)
        progress[folder.name] = len(existing_content)
    return progress


def run_until_all_complete(root_dir: Path):
    total_started_at = time.perf_counter()
    round_no = 1
    while round_no <= MAX_ROUNDS:
        tasks = find_pending_tasks(root_dir)
        if not tasks:
            print(f"全部正文已完成，总耗时 {format_duration(time.perf_counter() - total_started_at)}")
            return

        before_progress = snapshot_progress(tasks)
        tracker = ProgressTracker([folder for folder, _ in tasks], round_no)
        tracker.render()

        try:
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                futures = [executor.submit(process_folder, folder, outline, tracker) for folder, outline in tasks]
                for future in as_completed(futures):
                    future.result()
                    tracker.render()
        except FatalClaudeError as error:
            print(f"\n检测到 Claude API/账号错误，已停止本次自动写作：{error}")
            return

        failed, _ = tracker.finalize()

        if not has_pending_outputs(root_dir):
            if failed:
                print("\n最终仍有失败任务：")
                for name, reason in failed:
                    print(f"- {name}: {reason}")
            print(f"\n全部正文已完成，总耗时 {format_duration(time.perf_counter() - total_started_at)}")
            return

        remaining_count = len(find_pending_tasks(root_dir))
        after_progress = snapshot_progress(tasks)
        if after_progress == before_progress:
            print("\n本轮没有产生任何可用正文增量，已停止，避免继续空转消耗 token。")
            if failed:
                print("失败任务：")
                for name, reason in failed:
                    print(f"- {name}: {reason}")
            return

        print(f"\n检测到仍有 {remaining_count} 个未完成任务，{RETRY_DELAY_SECONDS} 秒后继续下一轮补完...")
        round_no += 1
        time.sleep(RETRY_DELAY_SECONDS)

    remaining_count = len(find_pending_tasks(root_dir))
    if remaining_count:
        print(f"\n已达到最大轮数 {MAX_ROUNDS}，仍有 {remaining_count} 个未完成任务，已停止，避免继续消耗 token。")


def main():
    run_until_all_complete(ROOT_DIR)


if __name__ == "__main__":
    main()
