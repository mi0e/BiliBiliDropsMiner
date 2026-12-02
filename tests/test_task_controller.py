from __future__ import annotations

import unittest
from unittest.mock import patch

from bilibili_drops_miner.client_parts.models import (
    MissionRewardClaimResult,
    TaskCheckpointProgress,
    TaskProgress,
)
from bilibili_drops_miner.gui_parts.task_controller import (
    TaskController,
    classify_auto_claim_task_ids,
)
from bilibili_drops_miner.gui_parts.task_presenter import format_task_progress


class _Recorder:
    def __init__(self) -> None:
        self.cookie = "SESSDATA=fake"
        self.room_ids = [23612045]
        self.task_ids = ["task-a"]
        self.warnings: list[tuple[str, str]] = []
        self.texts: list[str] = []
        self.watch_time_texts: list[str] = []
        self.completions: list[tuple[str, bool]] = []
        self.auto_claim_enabled = False
        self.auto_shutdown_enabled = False
        self.shutdown_triggers: list[None] = []

    def build_controller(self) -> TaskController:
        return TaskController(
            get_cookie=lambda: self.cookie,
            get_room_ids=lambda: list(self.room_ids),
            get_task_ids=lambda: list(self.task_ids),
            show_warning=lambda title, msg: self.warnings.append((title, msg)),
            set_task_progress_text=self.texts.append,
            set_live_watch_time_text=self.watch_time_texts.append,
            complete_task_refresh=self._complete_task_refresh,
            post_ui_task=self._post_ui_task,
            get_auto_claim_enabled=lambda: self.auto_claim_enabled,
            get_auto_shutdown_enabled=lambda: self.auto_shutdown_enabled,
            notify_all_tasks_complete=lambda: self.shutdown_triggers.append(None),
        )

    def _complete_task_refresh(self, result_text: str, rerun: bool) -> None:
        self.completions.append((result_text, rerun))
        self.texts.append(result_text)

    def _post_ui_task(self, callback, *args, **kwargs) -> None:
        callback(*args, **kwargs)


class _FakeThread:
    instances: list[_FakeThread] = []

    def __init__(self, *, target, daemon: bool, name: str) -> None:
        self.target = target
        self.daemon = daemon
        self.name = name
        self.started = False
        self.__class__.instances.append(self)

    def start(self) -> None:
        self.started = True


class _FakeClient:
    def __init__(self, cookie: str) -> None:
        self.cookie = cookie
        self.closed = False

    async def get_task_progress(self, task_ids: list[str]) -> list[TaskProgress]:
        return [
            TaskProgress(
                task_id=task_ids[0],
                task_name="观看直播60分钟",
                status=1,
                cur_value=30,
                limit_value=60,
            )
        ]

    async def close(self) -> None:
        self.closed = True


class _CompletedFakeClient(_FakeClient):
    claim_requests: list[list[str]] = []
    claim_success = True

    async def get_task_progress(self, task_ids: list[str]) -> list[TaskProgress]:
        return [
            TaskProgress(
                task_id=task_ids[0],
                task_name="观看直播120分钟",
                status=1,
                cur_value=60,
                limit_value=120,
                check_points=[
                    TaskCheckpointProgress(
                        sid="child-done",
                        alias="观看60分钟",
                        status=3,
                        cur_value=60,
                        limit_value=60,
                    ),
                    TaskCheckpointProgress(
                        sid="child-pending",
                        alias="观看120分钟",
                        status=1,
                        cur_value=60,
                        limit_value=120,
                    ),
                ],
            )
        ]

    async def receive_all_mission_rewards(
        self,
        task_ids: list[str],
    ) -> list[MissionRewardClaimResult]:
        self.__class__.claim_requests.append(list(task_ids))
        success = self.__class__.claim_success
        return [
            MissionRewardClaimResult(
                task_id="child-done",
                task_name="观看60分钟",
                reward_name="奖励",
                status=6 if success else 3,
                message="领取成功" if success else "领取失败",
                success=success,
                skipped=False,
                code=0 if success else -1,
            )
        ]


class _AllCompleteFakeClient(_FakeClient):
    async def get_task_progress(self, task_ids: list[str]) -> list[TaskProgress]:
        return [
            TaskProgress(
                task_id=task_ids[0],
                task_name="观看直播60分钟",
                status=1,
                cur_value=60,
                limit_value=60,
            )
        ]


class _AllCompleteAutoClaimFakeClient(_AllCompleteFakeClient):
    async def receive_all_mission_rewards(
        self,
        task_ids: list[str],
    ) -> list[MissionRewardClaimResult]:
        return [
            MissionRewardClaimResult(
                task_id=task_ids[0],
                task_name="观看直播60分钟",
                reward_name="奖励",
                status=6,
                message="领取成功",
                success=True,
                skipped=False,
                code=0,
            )
        ]


class _PartialProgressFakeClient(_AllCompleteFakeClient):
    async def get_task_progress(self, task_ids: list[str]) -> list[TaskProgress]:
        return await super().get_task_progress(task_ids[:1])


class _FailingFakeClient(_FakeClient):
    async def get_task_progress(self, task_ids: list[str]) -> list[TaskProgress]:
        raise RuntimeError("network down")


class TaskControllerTest(unittest.TestCase):
    def setUp(self) -> None:
        _FakeThread.instances.clear()
        _CompletedFakeClient.claim_requests.clear()
        _CompletedFakeClient.claim_success = True

    def test_refresh_warns_when_manual_without_cookie(self) -> None:
        recorder = _Recorder()
        recorder.cookie = ""

        recorder.build_controller().refresh(manual=True)

        self.assertEqual(recorder.warnings, [("提示", "请先填写 Cookie")])
        self.assertEqual(recorder.texts, [])

    def test_refresh_sets_empty_task_text_without_task_ids(self) -> None:
        recorder = _Recorder()
        recorder.task_ids = []

        recorder.build_controller().refresh()

        self.assertEqual(recorder.warnings, [])
        self.assertEqual(recorder.texts, ["无任务数据（未填写任务 ID）"])

    def test_refresh_queues_second_request_while_inflight(self) -> None:
        recorder = _Recorder()
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _FakeClient,
            ),
        ):
            controller.refresh()
            controller.refresh()

            self.assertEqual(len(_FakeThread.instances), 1)
            self.assertEqual(_FakeThread.instances[0].name, "gui-task-refresh")
            self.assertEqual(
                recorder.texts,
                ["正在刷新任务进度...", "已有刷新进行中，已排队下一次刷新..."],
            )

            _FakeThread.instances[0].target()

        self.assertEqual(len(recorder.completions), 1)
        result_text, rerun = recorder.completions[0]
        self.assertTrue(rerun)
        self.assertIn("观看直播", result_text)

    def test_claim_rewards_reports_when_already_inflight(self) -> None:
        recorder = _Recorder()
        controller = recorder.build_controller()

        with patch(
            "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
            _FakeThread,
        ):
            controller.claim_rewards()
            controller.claim_rewards()

        self.assertEqual(len(_FakeThread.instances), 1)
        self.assertEqual(_FakeThread.instances[0].name, "gui-reward-claim")
        self.assertEqual(
            recorder.texts,
            ["正在领取全部可领取奖励...", "已有领奖任务进行中，请稍候..."],
        )

    def test_auto_claim_triggers_once_and_marks_successful_task(self) -> None:
        recorder = _Recorder()
        recorder.auto_claim_enabled = True
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _CompletedFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()

            self.assertEqual(
                [thread.name for thread in _FakeThread.instances],
                ["gui-task-refresh", "gui-reward-claim"],
            )
            self.assertIn("正在自动领取奖励", recorder.texts[-1])

            _FakeThread.instances[1].target()
            self.assertEqual(_CompletedFakeClient.claim_requests, [["task-a"]])
            self.assertIn("自动领取\n领取结果", recorder.texts[-1])

            # 服务端进度短暂仍为完成态时，运行期标记阻止重复领取。
            controller.refresh(manual=False)
            _FakeThread.instances[2].target()

        self.assertEqual(
            [thread.name for thread in _FakeThread.instances],
            ["gui-task-refresh", "gui-reward-claim", "gui-task-refresh"],
        )
        self.assertEqual(_CompletedFakeClient.claim_requests, [["task-a"]])

    def test_auto_claim_disabled_does_not_trigger(self) -> None:
        recorder = _Recorder()
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _CompletedFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()

        self.assertEqual(len(_FakeThread.instances), 1)
        self.assertEqual(_CompletedFakeClient.claim_requests, [])

    def test_failed_auto_claim_is_retried_on_next_refresh(self) -> None:
        recorder = _Recorder()
        recorder.auto_claim_enabled = True
        controller = recorder.build_controller()
        _CompletedFakeClient.claim_success = False

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _CompletedFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()
            _FakeThread.instances[1].target()

            controller.refresh(manual=False)
            _FakeThread.instances[2].target()
            _FakeThread.instances[3].target()

        self.assertEqual(
            _CompletedFakeClient.claim_requests,
            [["task-a"], ["task-a"]],
        )

    def test_auto_claim_classification_and_claimed_progress_marker(self) -> None:
        progresses = [
            TaskProgress(
                task_id="claimed",
                task_name="已领取任务",
                status=6,
                cur_value=1,
                limit_value=1,
            ),
            TaskProgress(
                task_id="pending",
                task_name="未完成任务",
                status=1,
                cur_value=0,
                limit_value=1,
            ),
        ]

        completed, claimed, incomplete = classify_auto_claim_task_ids(progresses)

        self.assertEqual(completed, set())
        self.assertEqual(claimed, {"claimed"})
        self.assertEqual(incomplete, {"pending"})
        self.assertIn("✔ 已领取", format_task_progress(progresses))

    def test_all_tasks_complete_triggers_auto_shutdown_once(self) -> None:
        recorder = _Recorder()
        recorder.auto_shutdown_enabled = True
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _AllCompleteFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()
            self.assertEqual(len(recorder.shutdown_triggers), 1)

            controller.refresh(manual=False)
            _FakeThread.instances[1].target()

        self.assertEqual(len(recorder.shutdown_triggers), 1)

    def test_incomplete_task_does_not_trigger_auto_shutdown(self) -> None:
        recorder = _Recorder()
        recorder.auto_shutdown_enabled = True
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _FakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()

        self.assertEqual(recorder.shutdown_triggers, [])

    def test_auto_shutdown_disabled_does_not_trigger(self) -> None:
        recorder = _Recorder()
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _AllCompleteFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()

        self.assertEqual(recorder.shutdown_triggers, [])

    def test_failed_task_refresh_does_not_trigger_auto_shutdown(self) -> None:
        recorder = _Recorder()
        recorder.auto_shutdown_enabled = True
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _FailingFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()

        self.assertEqual(recorder.shutdown_triggers, [])

    def test_missing_selected_task_id_does_not_trigger_auto_shutdown(self) -> None:
        recorder = _Recorder()
        recorder.auto_shutdown_enabled = True
        recorder.task_ids = ["task-a", "task-b"]
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _PartialProgressFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()

        self.assertEqual(recorder.shutdown_triggers, [])

    def test_auto_shutdown_waits_for_auto_claim(self) -> None:
        recorder = _Recorder()
        recorder.auto_shutdown_enabled = True
        recorder.auto_claim_enabled = True
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _AllCompleteAutoClaimFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()

            self.assertEqual(recorder.shutdown_triggers, [])
            self.assertEqual(
                [thread.name for thread in _FakeThread.instances],
                ["gui-task-refresh", "gui-reward-claim"],
            )

            _FakeThread.instances[1].target()

        self.assertEqual(len(recorder.shutdown_triggers), 1)

    def test_reset_all_tasks_complete_allows_trigger_again(self) -> None:
        recorder = _Recorder()
        recorder.auto_shutdown_enabled = True
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _AllCompleteFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()
            self.assertEqual(len(recorder.shutdown_triggers), 1)

            controller.reset_all_tasks_complete()
            controller.refresh(manual=False)
            _FakeThread.instances[1].target()

        self.assertEqual(len(recorder.shutdown_triggers), 2)


    def test_failed_refresh_clears_task_complete_state(self) -> None:
        recorder = _Recorder()
        recorder.auto_shutdown_enabled = True
        controller = recorder.build_controller()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _AllCompleteFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[0].target()
            controller.reset_all_tasks_complete()

        with (
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.threading.Thread",
                _FakeThread,
            ),
            patch(
                "bilibili_drops_miner.gui_parts.task_controller.BilibiliClient",
                _FailingFakeClient,
            ),
        ):
            controller.refresh(manual=False)
            _FakeThread.instances[1].target()

        self.assertFalse(controller._all_tasks_done)
        self.assertEqual(len(recorder.shutdown_triggers), 1)


if __name__ == "__main__":
    unittest.main()
