"""UI 动效升级（v1.0.2）静态测试。

覆盖：缓动/玻璃令牌齐全且四主题都有玻璃令牌；开关弹簧回弹与
按压拉伸几何；卡片 stagger 入场与延迟封顶；减少动态与动效开关
双通道关闭新动画；数字滚动 JS 接线（顶栏三数字+看板大数字、
可打断、旧值存 dataset、关闭动效直接落定）；THIRD_PARTY_NOTICES
登记动效灵感来源与许可证且声明未引入代码。
运行：python3 -m unittest tests.test_ui_motion -v
"""
import re
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent


def read(rel):
    return (PROJECT / rel).read_text(encoding="utf-8")


class TestMotionTokensAndGlass(unittest.TestCase):
    def setUp(self):
        self.css = read("static/style.css")

    def test_easing_and_duration_tokens(self):
        for token in ("--ease-out:cubic-bezier(.22,1,.36,1)",
                      "--ease-in-out:cubic-bezier(.65,0,.35,1)",
                      "--ease-spring:cubic-bezier(.34,1.56,.64,1)",
                      "--ease-spring-soft:cubic-bezier(.34,1.3,.64,1)",
                      "--dur-fast:140ms", "--dur:220ms", "--dur-slow:360ms"):
            self.assertIn(token, self.css)

    def test_glass_tokens_in_all_four_themes(self):
        # ink(:root)/cloud/forest/sunset 各一组玻璃令牌
        for token in ("--glass-bg:", "--glass-border:", "--glass-highlight:"):
            self.assertGreaterEqual(self.css.count(token), 4, token)
        # 悬浮/吸顶层用真 backdrop 玻璃，静态 stat 卡只用高光边
        for needle in ("backdrop-filter:blur(14px) saturate(1.4)",
                       "backdrop-filter:blur(16px) saturate(1.4)",
                       "backdrop-filter:blur(18px) saturate(1.4)",
                       "inset 0 1px 0 var(--glass-highlight)"):
            self.assertIn(needle, self.css)
        stat = re.search(r"\.stat\{[^}]+\}", self.css).group(0)
        self.assertNotIn("backdrop-filter", stat)


class TestSwitchSpringAndStagger(unittest.TestCase):
    def setUp(self):
        self.css = read("static/style.css")

    def test_switch_spring_and_press_stretch(self):
        # 大开关：弹簧位移 + 按压拉伸 + 开启态锚定右缘
        self.assertIn("transition:transform .32s var(--ease-spring)",
                      self.css)
        self.assertIn(".toggle-switch:active .track::before{width:24px}",
                      self.css)
        self.assertIn(
            ".toggle-switch input:checked:active + .track::before"
            "{width:24px;transform:translate(20px,-50%)}", self.css)
        # 小开关（权限行）同理
        self.assertIn("transition:transform .3s var(--ease-spring)",
                      self.css)
        self.assertIn(
            '.switch-row input[type="checkbox"]:checked:active::before'
            "{width:17px;transform:translate(11px,-50%)}", self.css)

    def test_card_stagger_capped(self):
        self.assertIn("@keyframes cardIn", self.css)
        self.assertIn("animation:cardIn var(--dur-slow) var(--ease-out) both",
                      self.css)
        for delay in ("40ms", "80ms", "120ms", "160ms", "200ms", "240ms"):
            self.assertIn(f"animation-delay:{delay}", self.css)
        # 第 7 个起同延迟封顶，长列表尾部不等太久
        self.assertIn(":nth-child(n+7)", self.css)

    def test_reduced_motion_and_no_motion_disable_new_animation(self):
        # 系统偏好：媒体块在文件后段覆盖 .view 与新入场动画
        tail = self.css[self.css.rindex("@media (prefers-reduced-motion:reduce)"):]
        for needle in (".view,#modal,.toast,.theme-menu",
                       ".stat-grid>.stat", ".example-list>.example-row",
                       "#office-role-cards>.role-state-card",
                       "animation:none"):
            self.assertIn(needle, tail)
        self.assertIn(
            "body.no-motion .stat-grid>.stat,"
            "body.no-motion .example-list>.example-row", self.css)
        # 过渡压到 .01ms 的既有双通道规则仍在（弹簧过渡一并停用）
        self.assertGreaterEqual(
            self.css.count("transition-duration:.01ms!important"), 2)


class TestNumberRollingWiring(unittest.TestCase):
    def setUp(self):
        self.js = read("static/app.js")

    def test_motion_allowed_double_channel(self):
        self.assertIn("function motionAllowed()", self.js)
        self.assertIn('classList.contains("no-motion")', self.js)
        self.assertIn('"(prefers-reduced-motion: reduce)"', self.js)

    def test_animate_number_interruptible_and_settles(self):
        self.assertIn("function animateNumber(el, from, to, format, dur)",
                      self.js)
        self.assertIn("cancelAnimationFrame(el._numRaf || 0)", self.js)
        self.assertIn("1 - Math.pow(1 - t, 5)", self.js)  # easeOutQuint
        self.assertIn("requestAnimationFrame(frame)", self.js)
        # 关闭动效/无旧值/值未变：直接落定终值
        self.assertIn("!motionAllowed() || from == null", self.js)

    def test_topbar_and_dashboard_numbers_roll(self):
        for needle in ('setGstatNumber("#gstat-running", "执行中 "',
                       'setGstatNumber("#gstat-approvals", "待审批 "',
                       'setGstatNumber("#gstat-cost", "今日成本 "',
                       "el.dataset.numValue"):
            self.assertIn(needle, self.js)
        # 看板大数字从 0 滚入，金额走 fmtMoney
        self.assertIn("animateNumber(el, 0, raw", self.js)
        self.assertIn("? fmtMoney : (v) => String(Math.round(v))", self.js)


class TestThirdPartyMotionNotice(unittest.TestCase):
    def test_notice_lists_sources_licenses_and_clean_room(self):
        text = read("THIRD_PARTY_NOTICES.md")
        self.assertIn("未引入其代码", text)
        self.assertIn("clean-room", text)
        for repo in ("rdev/liquid-glass-react", "motiondivision/motion",
                     "barvian/number-flow", "clauderic/dnd-kit",
                     "imskyleen/animate-ui", "DavidHDev/react-bits",
                     "magicuidesign/magicui", "gre/bezier-easing"):
            self.assertIn(repo, text)
        # Commons Clause 与付费附加如实标注
        self.assertIn("Commons Clause", text)
        self.assertIn("不可出售/再分发组件本身", text)
        self.assertIn("Motion+ 付费附加", text)
        self.assertIn("Pro 付费模板另售", text)


if __name__ == "__main__":
    unittest.main()
