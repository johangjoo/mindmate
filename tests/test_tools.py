import unittest

from app.tools.emotion_tool import EmotionTool
from app.tools.memory_tool import MemoryTool
from app.tools.registry import ToolRegistry
from app.tools.schedule_tool import ScheduleTool


class ToolTest(unittest.TestCase):
    """남겨둔 tool 파일만으로 동작하는 최소 테스트."""

    def test_schedule_tool_flow(self) -> None:
        tool = ScheduleTool()
        added = tool.execute("add", {"title": "회의"})
        listed = tool.execute("list", {})
        self.assertTrue(added["ok"])
        self.assertEqual(len(listed["data"]), 1)

    def test_memory_tool_search(self) -> None:
        tool = MemoryTool()
        tool.execute("save", {"topic": "food", "content": "사용자는 떡볶이를 좋아함"})
        result = tool.execute("search", {"keyword": "떡볶이"})
        self.assertEqual(len(result["data"]), 1)

    def test_emotion_tool_analyze(self) -> None:
        tool = EmotionTool()
        result = tool.execute("analyze", {"text": "오늘 너무 힘들어"})
        self.assertEqual(result["data"]["stress_level"], "high")

    def test_registry(self) -> None:
        registry = ToolRegistry()
        registry.register(ScheduleTool())
        self.assertEqual(registry.list_names(), ["schedule"])


if __name__ == "__main__":
    unittest.main()
