package cw.uitree;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.UiAutomation;
import android.graphics.Rect;
import android.graphics.RectF;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Build;
import android.os.Bundle;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.Parcelable;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.Callable;

/**
 * 常驻读控件树：app_process 以 shell 身份运行，连一次 UiAutomation，之后每问一次回一份。
 * 请求：'T' 读控件树；'I' + 4 字节长度 + UTF-8 文字 = 接着写进光标所在的输入框；
 * 'C' + 两个 4 字节整数（点的位置，负数 = 不管点哪）= 点的就是正在写的框时清空它；'F' = 正在写的框里现在的字。
 *回复都是 4 字节长度 + UTF-8 JSON。连接断开就退出。
 */
public final class UiTreeServer {
    private static final int CARET_TRIES = 8, FRAME_MS = 16;  // 光标位置最多问几次、隔多久（一帧）
    private static final int WRITTEN_TRIES = 40;  // 写进去以后最多等几帧：网页里的框过一会儿才报新的字
    private static final int MAX_NODES = 4000;
    private static final int MAX_DEPTH = 80;
    private static final int MAX_TEXT = 2000;

    private static final int CLICKABLE = 1, LONG_CLICKABLE = 2, EDITABLE = 4, CHECKABLE = 8, CHECKED = 16, SELECTED = 32,
            FOCUSED = 64, SCROLLABLE = 128, DISABLED = 256, PASSWORD = 512,
            SCROLL_UP = 1024, SCROLL_DOWN = 2048, SCROLL_LEFT = 4096, SCROLL_RIGHT = 8192, SLIDER = 16384,
            BACKWARD = 32768, FORWARD = 65536;

    /** 一次取一批子孙：应用主线程忙（在放视频）时每问一次要等一帧，一个个问几百个控件要好几秒。安卓 13 起才有。 */
    private static final boolean BATCH = Build.VERSION.SDK_INT >= 33;
    private static final int PREFETCH = AccessibilityNodeInfo.FLAG_PREFETCH_DESCENDANTS_DEPTH_FIRST
            | AccessibilityNodeInfo.FLAG_PREFETCH_SIBLINGS
            | AccessibilityNodeInfo.FLAG_PREFETCH_UNINTERRUPTIBLE;

    private static final int WEB_PREFETCH = AccessibilityNodeInfo.FLAG_PREFETCH_DESCENDANTS_BREADTH_FIRST
            | AccessibilityNodeInfo.FLAG_PREFETCH_UNINTERRUPTIBLE;

    private static final int BELOW_ENOUGH = 12, LONG_LIST = 30, SPILL_LOOK = 3;
    private static final int SLIVER = Math.round(3 * android.content.res.Resources.getSystem().getDisplayMetrics().density);
    private static boolean web;  // 上一份里有网页视图

    private int left;

    public static void main(String[] args) throws Exception {
        Looper.prepareMainLooper();
        UiAutomation ui = connect();
        AccessibilityServiceInfo info = ui.getServiceInfo();
        info.flags |= AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS
                | AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS
                | AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
        ui.setServiceInfo(info);
        try (LocalServerSocket server = new LocalServerSocket(args[0]); LocalSocket socket = server.accept()) {
            DataInputStream in = new DataInputStream(socket.getInputStream());
            DataOutputStream out = new DataOutputStream(socket.getOutputStream());
            out.writeByte(1);
            for (int asked = in.read(); asked == 'T' || asked == 'I' || asked == 'C' || asked == 'F'; asked = in.read()) {
                JSONObject answer;
                if (asked == 'I') {
                    String words = body(in);
                    answer = safely(() -> insert(ui, words));
                } else if (asked == 'C') {
                    int x = in.readInt(), y = in.readInt();
                    answer = safely(() -> clear(ui, x, y));
                } else {
                    boolean tree = asked == 'T';
                    answer = safely(() -> tree ? new UiTreeServer().read(ui) : focused(ui));
                }
                byte[] body = answer.toString().getBytes(StandardCharsets.UTF_8);
                out.writeInt(body.length);
                out.write(body);
                out.flush();
            }
        } finally {
            try {
                UiAutomation.class.getMethod("disconnect").invoke(ui);
            } catch (ReflectiveOperationException ignored) {
                // 进程马上退出，系统会自己收回
            }
            System.exit(0);
        }
    }

    /** 换页时控件说没就没，读到一半会抛异常：这一次答空的，服务不退（重新起一次要一秒多）。 */
    private static JSONObject safely(Callable<JSONObject> work) {
        try {
            return work.call();
        } catch (Exception e) {
            e.printStackTrace();
            return new JSONObject();
        }
    }

    /** UiAutomation 的构造和 connect 不是公开接口（uiautomator 命令自己也是这样用的）。 */
    private static UiAutomation connect() throws Exception {
        HandlerThread thread = new HandlerThread("ui-automation");
        thread.start();
        Class<?> connection = Class.forName("android.app.UiAutomationConnection");
        Constructor<?> make = UiAutomation.class.getDeclaredConstructor(Looper.class,
                Class.forName("android.app.IUiAutomationConnection"));
        make.setAccessible(true);
        UiAutomation ui = (UiAutomation) make.newInstance(thread.getLooper(), connection.getDeclaredConstructor().newInstance());
        Method connect = UiAutomation.class.getDeclaredMethod("connect", int.class);
        connect.setAccessible(true);
        connect.invoke(ui, UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);  // 不挤掉用户自己开的读屏
        return ui;
    }

    private static String body(DataInputStream in) throws Exception {
        byte[] body = new byte[in.readInt()];
        in.readFully(body);
        return new String(body, StandardCharsets.UTF_8);
    }

    /** 写进光标所在的输入框（光标处接着写），不经过剪贴板和输入法。没有输入框、是密码框、应用不认的 ok 是 false，框里不变；写成了带上光标的位置。 */
    private static JSONObject insert(UiAutomation ui, String text) throws Exception {
        JSONObject no = new JSONObject().put("ok", false);
        AccessibilityNodeInfo box = ui.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (box == null || !box.isEditable() || box.isPassword()) return no;
        String old = text(box);
        int from = box.getTextSelectionStart(), to = box.getTextSelectionEnd();
        if (from < 0 || to < 0 || Math.max(from, to) > old.length()) from = to = old.length();
        int start = Math.min(from, to), end = start + text.length();
        String whole = old.substring(0, start) + text + old.substring(Math.max(from, to));
        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, whole);
        if (!box.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) return no;
        Bundle caret = new Bundle();
        caret.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, end);
        caret.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, end);
        box.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, caret);
        if (!settles(box, old, whole)) return no;
        return new JSONObject().put("ok", true).put("caret", box(caretBox(box, whole, end)));
    }

    /** 等框里的字从 old 变过来：变成 whole，或者变成了应用自己排过的样子（电话号码加空格）都算写进去了；一直是 old 才是没写成。 */
    private static boolean settles(AccessibilityNodeInfo box, String old, String whole) throws InterruptedException {
        for (int tries = 0; tries < WRITTEN_TRIES; tries++) {
            if (tries > 0) Thread.sleep(FRAME_MS);
            if (!box.refresh()) return true;  // 写完框就换掉了（换到结果页）：已经交给应用了，不能再写一遍
            String now = text(box);
            if (now.equals(whole) || !now.equals(old)) return true;
        }
        return false;
    }

    private static String text(AccessibilityNodeInfo box) {
        CharSequence now = box.getText();
        return now == null || box.isShowingHintText() ? "" : now.toString();
    }

    /** 点的是正在写的框（x 是负数 = 按了全选，不看位置）：清空它，接着写的就是替换。 */
    private static JSONObject clear(UiAutomation ui, int x, int y) throws Exception {
        JSONObject no = new JSONObject().put("ok", false);
        AccessibilityNodeInfo box = ui.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (box == null || !box.isEditable() || box.isPassword()) return no;
        Rect r = new Rect();
        box.getBoundsInScreen(r);
        String old = text(box);
        if (old.isEmpty() || (x >= 0 && !r.contains(x, y))) return no;
        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, "");
        return new JSONObject().put("ok", box.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
                && settles(box, old, ""));
    }

    /** 正在写的框里现在的字；没有框、是密码框就不带 text。 */
    private static JSONObject focused(UiAutomation ui) throws Exception {
        AccessibilityNodeInfo box = ui.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        boolean readable = box != null && box.isEditable() && !box.isPassword();
        return readable ? new JSONObject().put("text", text(box)) : new JSONObject();
    }

    /** 光标在屏幕上的位置（宽是 0）：前一个字的右边；应用不报字的位置就是输入框的左边。 */
    private static Rect caretBox(AccessibilityNodeInfo box, String text, int at) throws InterruptedException {
        Rect whole = new Rect();
        box.getBoundsInScreen(whole);
        whole.right = whole.left;
        if (at <= 0) return whole;
        int from = text.offsetByCodePoints(at, -1);
        Bundle args = new Bundle();
        args.putInt(AccessibilityNodeInfo.EXTRA_DATA_TEXT_CHARACTER_LOCATION_ARG_START_INDEX, from);
        args.putInt(AccessibilityNodeInfo.EXTRA_DATA_TEXT_CHARACTER_LOCATION_ARG_LENGTH, at - from);
        String key = AccessibilityNodeInfo.EXTRA_DATA_TEXT_CHARACTER_LOCATION_KEY;
        if (!box.getAvailableExtraData().contains(key)) return whole;
        Rect last = null;
        for (int tries = 0; tries < CARET_TRIES && last == null; tries++) {  // 刚写进去、还没排好版时问不到：等一帧再问
            if (tries > 0) Thread.sleep(FRAME_MS);
            if (!box.refreshWithExtraData(key, args)) continue;
            Parcelable[] places = box.getExtras().getParcelableArray(key);
            for (Parcelable p : places == null ? new Parcelable[0] : places) {
                if (!(p instanceof RectF)) continue;
                RectF r = (RectF) p;
                int right = Math.round(Math.max(r.left, r.right));
                if (last == null || right > last.right) last = new Rect(right, Math.round(r.top), right, Math.round(r.bottom));
            }
        }
        return last == null ? whole : last;
    }

    /** 清掉系统替我们存着的控件：网页自己滚动、改内容时常常不通知，存着的就一直是旧的。做不到就算了。 */
    private static void forget(UiAutomation ui) {
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                UiAutomation.class.getMethod("clearCache").invoke(ui);
                return;
            }
            Class<?> client = Class.forName("android.view.accessibility.AccessibilityInteractionClient");
            Object one = client.getMethod("getInstance").invoke(null);
            if (Build.VERSION.SDK_INT == 33) {
                Method id = UiAutomation.class.getDeclaredMethod("getConnectionId");
                id.setAccessible(true);
                client.getMethod("clearCache", int.class).invoke(one, id.invoke(ui));
            } else {
                client.getMethod("clearCache").invoke(one);
            }
        } catch (ReflectiveOperationException | RuntimeException e) {
            System.err.println("clear cache: " + e);
        }
    }

    private JSONObject read(UiAutomation ui) throws Exception {
        if (web) forget(ui);
        web = false;
        left = MAX_NODES;
        JSONArray windows = new JSONArray();
        List<AccessibilityWindowInfo> all = ui.getWindows();
        for (AccessibilityWindowInfo w : all) {
            AccessibilityNodeInfo root = BATCH ? w.getRoot(PREFETCH) : w.getRoot();
            if (root == null) continue;
            Rect r = new Rect();
            w.getBoundsInScreen(r);
            JSONArray nodes = new JSONArray();
            walk(root, -1, 0, null, nodes);
            windows.put(new JSONObject().put("type", w.getType()).put("layer", w.getLayer()).put("active", w.isActive())
                    .put("package", String.valueOf(root.getPackageName())).put("box", box(r)).put("nodes", nodes));
        }
        return new JSONObject().put("windows", windows).put("cut", left <= 0);
    }

    private void walk(AccessibilityNodeInfo n, int parent, int depth, Rect outer, JSONArray out) {
        if (n == null || left-- <= 0 || depth > MAX_DEPTH) return;
        if (!n.isVisibleToUser()) {
            if (outer != null && spills(n)) {
                for (int i = 0; i < n.getChildCount(); i++) {
                    walk(BATCH ? n.getChild(i, WEB_PREFETCH) : n.getChild(i), parent, depth + 1, outer, out);
                }
            }
            return;
        }
        Rect r = new Rect();
        n.getBoundsInScreen(r);
        int flags = (n.isClickable() ? CLICKABLE : 0) | (n.isLongClickable() ? LONG_CLICKABLE : 0)
                | (n.isEditable() ? EDITABLE : 0) | (n.isCheckable() ? CHECKABLE : 0) | (n.isChecked() ? CHECKED : 0)
                | (n.isSelected() ? SELECTED : 0) | (n.isFocused() ? FOCUSED : 0) | (n.isScrollable() ? SCROLLABLE : 0)
                | (n.isEnabled() ? 0 : DISABLED) | (n.isPassword() ? PASSWORD : 0)
                | directions(n);
        int me = out.length();
        String kind = name(n.getClassName());
        boolean inWeb = outer != null || kind.contains("WebView");  // outer：网页里的才有，上一层的框
        web |= inWeb;
        out.put(new JSONArray().put(parent).put(kind).put(text(n.isPassword() ? null : n.getText()))
                .put(text(n.getContentDescription())).put(text(n.getHintText())).put(text(n.getViewIdResourceName()))
                .put(box(r)).put(flags).put(n.getDrawingOrder()));  // 最后一项：在同一个父控件里第几个画，大的盖着小的
        if (inWeb && offscreen(n, r, outer)) return;  // 长网页画面外的有几千个，每个都要现问：不往里走
        int how = inWeb ? WEB_PREFETCH : PREFETCH;
        int below = 0;  // 连着几个都压在下边：长列表后面的都在画面下面，不用再问
        int first = inWeb && n.getChildCount() > LONG_LIST ? firstShown(n, r) : 0;
        for (int i = first; i < n.getChildCount() && below < BELOW_ENOUGH; i++) {
            AccessibilityNodeInfo child = BATCH ? n.getChild(i, how) : n.getChild(i);
            walk(child, me, depth + 1, inWeb ? r : null, out);
            if (!inWeb || child == null) continue;
            Rect c = new Rect();
            child.getBoundsInScreen(c);
            below = c.bottom == r.bottom && offscreen(child, c, r) ? below + 1 : 0;
        }
    }

    /** 网页里的外壳高度是 0、内容溢出来照样显示（很常见）：外壳报不可见，里面的却看得见。只看头几个，滚出画面的长内容不逐个问。 */
    private static boolean spills(AccessibilityNodeInfo shell) {
        for (int i = 0; i < Math.min(shell.getChildCount(), SPILL_LOOK); i++) {
            AccessibilityNodeInfo child = BATCH ? shell.getChild(i, WEB_PREFETCH) : shell.getChild(i);
            if (child != null && child.isVisibleToUser()) return true;
        }
        return false;
    }

    /** 网页里滚出画面的：Chromium 把它压成贴着上一层上边或下边的一条缝，新一点的另外写明在画面外。 */
    private static boolean offscreen(AccessibilityNodeInfo n, Rect r, Rect outer) {
        if (n.getExtras().getBoolean("AccessibilityNodeInfo.offscreen")) return true;
        return outer != null && r.height() > 0 && r.height() <= SLIVER && outer.height() > 4 * SLIVER
                && (r.top == outer.top || r.bottom == outer.bottom);
    }

    /** 网页长列表里第一个没滚到上面去的：按顺序排的，折半找，不用从头一个个问。 */
    private static int firstShown(AccessibilityNodeInfo list, Rect box) {
        int low = 0, high = list.getChildCount();
        while (low < high) {
            int mid = (low + high) / 2;
            AccessibilityNodeInfo child = list.getChild(mid);
            if (child == null) return 0;
            Rect r = new Rect();
            child.getBoundsInScreen(r);
            if (r.top == box.top && offscreen(child, r, box)) low = mid + 1;
            else high = mid;
        }
        return low;
    }

    /** 现在能往哪边滚（控件自己报的，有的只说能滚、不说方向）；能拖的进度条。 */
    private static int directions(AccessibilityNodeInfo n) {
        int out = 0;
        for (AccessibilityNodeInfo.AccessibilityAction a : n.getActionList()) {
            int id = a.getId();
            if (id == android.R.id.accessibilityActionSetProgress) out |= SLIDER;
            if (!n.isScrollable()) continue;
            if (id == AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD) out |= BACKWARD;
            else if (id == AccessibilityNodeInfo.ACTION_SCROLL_FORWARD) out |= FORWARD;
            else if (id == android.R.id.accessibilityActionScrollUp) out |= SCROLL_UP;
            else if (id == android.R.id.accessibilityActionScrollDown) out |= SCROLL_DOWN;
            else if (id == android.R.id.accessibilityActionScrollLeft) out |= SCROLL_LEFT;
            else if (id == android.R.id.accessibilityActionScrollRight) out |= SCROLL_RIGHT;
        }
        return out;
    }

    private static JSONArray box(Rect r) {
        return new JSONArray().put(r.left).put(r.top).put(r.right).put(r.bottom);
    }

    private static String name(CharSequence full) {
        String s = full == null ? "" : full.toString();
        return s.substring(s.lastIndexOf('.') + 1);
    }

    private static String text(CharSequence s) {
        return s == null ? "" : s.length() > MAX_TEXT ? s.subSequence(0, MAX_TEXT).toString() : s.toString();
    }
}
