package com.pineacam.locker;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity {
    private static final int INK = Color.rgb(20, 38, 71);
    private static final int MUTED = Color.rgb(111, 137, 164);
    private static final int GREEN = Color.rgb(48, 157, 172);
    private static final int PALE = Color.rgb(216, 246, 247);
    private static final int LINE = Color.rgb(224, 238, 244);
    private static final int BACKGROUND = Color.rgb(235, 249, 251);
    private static final int HERO = Color.rgb(215, 247, 250);
    private static final int NAVY = Color.rgb(20, 38, 71);
    private static final int TEAL_DARK = Color.rgb(42, 126, 145);

    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final List<InventoryRow> inventory = new ArrayList<>();
    private final List<HistoryRow> history = new ArrayList<>();
    private final List<CaptureRow> captures = new ArrayList<>();
    private final List<String> alerts = new ArrayList<>();
    private LinearLayout root;
    private LinearLayout content;
    private TextView connection;
    private TextView footer;
    private int selectedBox = 0;
    private String server;
    private String token;
    private boolean busy;
    private boolean legacyApi;
    private int activeTab = 0;
    private String connectionLabel = "未连接电脑服务器";
    private int connectionColor = MUTED;
    private boolean alertsAvailable;
    private boolean historySupported;
    private boolean captureSupported;
    private boolean captureEnabled;
    private int captureRetentionDays = 30;
    private String historyMessage = "连接盒端后点击刷新读取存取历史。";
    private String captureMessage = "连接盒端后点击刷新读取抓拍记录。";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Window window = getWindow();
        window.setStatusBarColor(Color.rgb(249, 251, 249));
        window.setNavigationBarColor(Color.rgb(249, 251, 249));
        window.getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        server = getPreferences(MODE_PRIVATE).getString("server", "");
        token = getPreferences(MODE_PRIVATE).getString("token", "");
        legacyApi = getPreferences(MODE_PRIVATE).getBoolean("legacy_api", true);
        render();
        if (!server.isEmpty() && (legacyApi || !token.isEmpty())) refresh();
    }

    @Override
    protected void onDestroy() {
        io.shutdownNow();
        super.onDestroy();
    }

    private int dp(float value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }

    private GradientDrawable shape(int color, int stroke, int radius) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(color);
        drawable.setCornerRadius(dp(radius));
        if (stroke != 0) drawable.setStroke(dp(1), stroke);
        return drawable;
    }

    private TextView text(String value, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        if (bold) view.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        view.setIncludeFontPadding(false);
        return view;
    }

    private LinearLayout column() {
        LinearLayout view = new LinearLayout(this);
        view.setOrientation(LinearLayout.VERTICAL);
        return view;
    }

    private LinearLayout row() {
        LinearLayout view = new LinearLayout(this);
        view.setOrientation(LinearLayout.HORIZONTAL);
        view.setGravity(Gravity.CENTER_VERTICAL);
        return view;
    }

    private LinearLayout.LayoutParams lp(int width, int height) {
        return new LinearLayout.LayoutParams(width < 0 ? width : dp(width), height < 0 ? height : dp(height));
    }

    private void render() {
        root = column();
        root.setBackgroundColor(BACKGROUND);
        setContentView(root);

        LinearLayout header = row();
        header.setBackgroundColor(Color.rgb(253, 255, 255));
        header.setPadding(dp(20), dp(13), dp(18), dp(13));

        ImageView mark = new ImageView(this);
        mark.setImageResource(R.drawable.app_icon);
        mark.setScaleType(ImageView.ScaleType.CENTER_INSIDE);
        mark.setPadding(dp(10), dp(10), dp(10), dp(10));
        mark.setBackground(shape(PALE, 0, 15));
        header.addView(mark, lp(48, 48));

        LinearLayout brand = column();
        brand.setPadding(dp(11), 0, 0, 0);
        brand.addView(text("42Box", 17, INK, true));
        TextView brandSub = text("SMART STORAGE", 9, MUTED, false);
        brandSub.setLetterSpacing(0.16f);
        brandSub.setPadding(0, dp(5), 0, 0);
        brand.addView(brandSub);
        header.addView(brand, new LinearLayout.LayoutParams(0, -2, 1));

        TextView statusDot = text("●", 16, connectionColor, true);
        statusDot.setGravity(Gravity.CENTER);
        statusDot.setContentDescription(connectionLabel);
        statusDot.setBackground(shape(Color.rgb(249, 253, 255), LINE, 24));
        statusDot.setOnClickListener(v -> showSettings());
        header.addView(statusDot, lp(42, 42));
        root.addView(header);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        content = column();
        content.setPadding(dp(20), dp(24), dp(20), dp(22));
        scroll.addView(content);
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));

        if (activeTab == 0) {
            renderHomePage();
        } else if (activeTab == 1) {
            renderCabinetPage();
        } else if (activeTab == 2) {
            renderRecordsPage();
        } else if (activeTab == 3) {
            renderCapturePage();
        } else {
            renderSettingsPage();
        }

        addBottomNavigation();
    }

    private void renderHomePage() {
        TextView kicker = text("HOME STORAGE SYSTEM", 10, TEAL_DARK, false);
        kicker.setLetterSpacing(0.18f);
        content.addView(kicker);

        TextView heading = text("物品有序，随时可取。", 27, NAVY, true);
        LinearLayout.LayoutParams headingLp = lp(-1, -2);
        headingLp.topMargin = dp(9);
        content.addView(heading, headingLp);

        TextView subtitle = text("管理柜格，查看存取记录与取物照片。", 14, MUTED, false);
        LinearLayout.LayoutParams subtitleLp = lp(-1, -2);
        subtitleLp.topMargin = dp(8);
        subtitleLp.bottomMargin = dp(19);
        content.addView(subtitle, subtitleLp);

        LinearLayout hero = row();
        hero.setGravity(Gravity.CENTER_VERTICAL);
        hero.setPadding(dp(23), dp(17), dp(7), 0);
        hero.setBackground(shape(HERO, 0, 26));
        LinearLayout heroText = column();
        heroText.setPadding(0, 0, dp(5), dp(21));
        heroText.addView(text("你好，我是42Box助手", 19, NAVY, true));
        TextView heroSub = text("盒子听你说，手机替你记", 13, TEAL_DARK, false);
        heroSub.setPadding(0, dp(8), 0, 0);
        heroText.addView(heroSub);
        hero.addView(heroText, new LinearLayout.LayoutParams(0, -2, 1));

        ImageView mascot = new ImageView(this);
        mascot.setImageResource(R.drawable.agent_mascot);
        mascot.setScaleType(ImageView.ScaleType.FIT_CENTER);
        hero.addView(mascot, lp(147, 166));
        LinearLayout.LayoutParams heroLp = lp(-1, 176);
        heroLp.bottomMargin = dp(16);
        content.addView(hero, heroLp);

        addHomeCard("柜格管理", "查看物品库存与提醒", v -> {
            activeTab = 1;
            render();
        });
        addHomeCard("最近记录", "查看存取历史与操作日志", v -> {
            openTab(2);
        });
        addHomeCard("Agent 助手", "查询库存、匹配场景并获得盒端反馈", v -> showAgentDialog());
        addHomeCard("取物抓拍", "查看照片、暂停拍摄和手动删除记录", v -> openTab(3));
    }

    private void renderCabinetPage() {
        TextView heading = text("柜格管理", 26, NAVY, true);
        content.addView(heading);
        TextView hint = text("查看物品库存与提醒；开门和取出分开确认。", 14, MUTED, false);
        LinearLayout.LayoutParams hintLp = lp(-1, -2);
        hintLp.topMargin = dp(8);
        hintLp.bottomMargin = dp(12);
        content.addView(hint, hintLp);

        LinearLayout statusRow = row();
        statusRow.setPadding(dp(14), dp(11), dp(14), dp(11));
        statusRow.setBackground(shape(Color.WHITE, LINE, 16));
        TextView status = text("盒端状态：" + connectionLabel, 12, connectionColor, false);
        statusRow.addView(status, new LinearLayout.LayoutParams(0, -2, 1));
        Button refresh = button("刷新", false);
        refresh.setOnClickListener(v -> refresh());
        statusRow.addView(refresh, lp(64, 38));
        LinearLayout.LayoutParams statusLp = lp(-1, -2);
        statusLp.bottomMargin = dp(2);
        content.addView(statusRow, statusLp);

        renderReminderCards();

        for (int box = 1; box <= 4; box++) addBox(box);
    }

    private void renderRecordsPage() {
        TextView heading = text("最近记录", 26, NAVY, true);
        content.addView(heading);
        TextView hint = text("查看存入、取出和操作结果。", 14, MUTED, false);
        LinearLayout.LayoutParams hintLp = lp(-1, -2);
        hintLp.topMargin = dp(8);
        hintLp.bottomMargin = dp(18);
        content.addView(hint, hintLp);

        LinearLayout statusRow = row();
        statusRow.setPadding(dp(14), dp(11), dp(14), dp(11));
        statusRow.setBackground(shape(Color.WHITE, LINE, 16));
        TextView status = text(historySupported ? "电脑端存取历史已同步" : historyMessage, 12,
                historySupported ? GREEN : MUTED, false);
        statusRow.addView(status, new LinearLayout.LayoutParams(0, -2, 1));
        Button refresh = button("刷新", false);
        refresh.setOnClickListener(v -> loadHistory());
        statusRow.addView(refresh, lp(64, 38));
        content.addView(statusRow, lp(-1, -2));

        if (!historySupported) {
            addInfoCard("存取记录", historyMessage, "等待电脑端接口");
        } else if (history.isEmpty()) {
            addInfoCard("存取记录", "电脑端还没有存入或取出记录。", "暂无记录");
        } else {
            for (HistoryRow record : history) addHistoryCard(record);
        }
    }

    private void renderCapturePage() {
        TextView heading = text("取物抓拍", 26, NAVY, true);
        content.addView(heading);
        TextView hint = text("照片由盒端在确认取出后保存，手机只查看记录。", 14, MUTED, false);
        LinearLayout.LayoutParams hintLp = lp(-1, -2);
        hintLp.topMargin = dp(8);
        hintLp.bottomMargin = dp(18);
        content.addView(hint, hintLp);

        LinearLayout statusRow = row();
        statusRow.setPadding(dp(14), dp(11), dp(14), dp(11));
        statusRow.setBackground(shape(Color.WHITE, LINE, 16));
        String captureText = captureSupported
                ? (captureEnabled ? "抓拍已开启 · 保存 30 天后自动清理" : "抓拍已暂停 · 电脑端仍保留历史记录")
                : captureMessage;
        TextView status = text(captureText, 12, captureSupported ? GREEN : MUTED, false);
        statusRow.addView(status, new LinearLayout.LayoutParams(0, -2, 1));
        if (captureSupported) {
            Button toggle = button(captureEnabled ? "暂停拍摄" : "恢复拍摄", false);
            toggle.setOnClickListener(v -> setCaptureEnabled(!captureEnabled));
            statusRow.addView(toggle, lp(96, 38));
        }
        Button refresh = button("刷新", false);
        refresh.setOnClickListener(v -> loadCaptures());
        statusRow.addView(refresh, lp(64, 38));
        content.addView(statusRow, lp(-1, -2));

        if (!captureSupported) {
            addInfoCard("本地照片记录", captureMessage, "等待电脑端接口");
        } else if (captures.isEmpty()) {
            addInfoCard("本地照片记录", "确认取出后才会生成抓拍记录；当前没有照片记录。", "不做人脸身份识别");
        } else {
            for (CaptureRow record : captures) addCaptureCard(record);
        }
    }

    private void renderSettingsPage() {
        TextView heading = text("我的", 26, NAVY, true);
        content.addView(heading);
        TextView hint = text("管理盒端连接和手机端设置。", 14, MUTED, false);
        LinearLayout.LayoutParams hintLp = lp(-1, -2);
        hintLp.topMargin = dp(8);
        hintLp.bottomMargin = dp(18);
        content.addView(hint, hintLp);
        addInfoCard("盒端连接", connectionLabel, server.isEmpty() ? "尚未设置服务器地址" : server);
        Button settings = button("服务器设置", true);
        settings.setOnClickListener(v -> showSettings());
        LinearLayout.LayoutParams settingsLp = lp(-1, 46);
        settingsLp.topMargin = dp(12);
        content.addView(settings, settingsLp);
    }

    private void addHomeCard(String title, String subtitle, View.OnClickListener listener) {
        LinearLayout card = row();
        card.setGravity(Gravity.CENTER_VERTICAL);
        card.setPadding(dp(21), dp(18), dp(16), dp(18));
        card.setBackground(shape(Color.WHITE, LINE, 20));
        LinearLayout copy = column();
        copy.addView(text(title, 18, NAVY, true));
        TextView detail = text(subtitle, 13, MUTED, false);
        detail.setPadding(0, dp(7), 0, 0);
        copy.addView(detail);
        card.addView(copy, new LinearLayout.LayoutParams(0, -2, 1));
        TextView arrow = text("›", 30, GREEN, false);
        arrow.setGravity(Gravity.CENTER);
        card.addView(arrow, lp(28, 40));
        card.setOnClickListener(listener);
        LinearLayout.LayoutParams cardLp = lp(-1, 102);
        cardLp.bottomMargin = dp(12);
        content.addView(card, cardLp);
    }

    private void addInfoCard(String title, String body, String tag) {
        LinearLayout card = column();
        card.setPadding(dp(18), dp(17), dp(18), dp(17));
        card.setBackground(shape(Color.WHITE, LINE, 18));
        card.addView(text(title, 17, NAVY, true));
        TextView detail = text(body, 13, MUTED, false);
        detail.setPadding(0, dp(9), 0, dp(12));
        card.addView(detail);
        TextView badge = text(tag, 11, TEAL_DARK, true);
        badge.setGravity(Gravity.CENTER);
        badge.setBackground(shape(PALE, 0, 14));
        card.addView(badge, lp(-1, 32));
        content.addView(card, lp(-1, -2));
    }

    private void renderReminderCards() {
        if (!alertsAvailable) {
            addInfoCard("库存与门状态提醒", "当前服务器没有同步提醒字段；连接新版电脑端后会显示低库存、临期和门状态提醒。", "等待提醒接口");
            return;
        }
        if (alerts.isEmpty()) {
            addInfoCard("库存与门状态提醒", "当前没有需要处理的提醒。", "状态正常");
            return;
        }
        for (String message : alerts) addInfoCard("需要处理的提醒", message, "请检查");
    }

    private void addHistoryCard(HistoryRow record) {
        LinearLayout card = column();
        card.setPadding(dp(18), dp(16), dp(18), dp(16));
        card.setBackground(shape(Color.WHITE, LINE, 18));
        LinearLayout.LayoutParams cardLp = lp(-1, -2);
        cardLp.topMargin = dp(10);
        content.addView(card, cardLp);
        LinearLayout titleRow = row();
        String operation = "take".equals(record.operation) ? "取出" : "store".equals(record.operation) ? "存入" : "更新";
        titleRow.addView(text(operation + " · " + record.item, 16, NAVY, true),
                new LinearLayout.LayoutParams(0, -2, 1));
        titleRow.addView(text(record.quantity > 0 ? "× " + record.quantity : "", 13, GREEN, true));
        card.addView(titleRow);
        card.addView(text(record.box > 0 ? record.box + "号格" : "未指定格子", 12, TEAL_DARK, false), lp(-1, 22));
        card.addView(text(record.time, 11, MUTED, false), lp(-1, 21));
        if (!record.result.isEmpty()) card.addView(text("结果：" + record.result, 12, INK, false), lp(-1, 22));
        if (!record.source.isEmpty()) card.addView(text("来源：" + record.source, 11, MUTED, false), lp(-1, 21));
    }

    private void addCaptureCard(CaptureRow record) {
        LinearLayout card = column();
        card.setPadding(dp(18), dp(16), dp(18), dp(16));
        card.setBackground(shape(Color.WHITE, LINE, 18));
        LinearLayout.LayoutParams cardLp = lp(-1, -2);
        cardLp.topMargin = dp(10);
        content.addView(card, cardLp);
        LinearLayout titleRow = row();
        titleRow.addView(text(record.item + " · " + record.slot + "号格", 16, NAVY, true),
                new LinearLayout.LayoutParams(0, -2, 1));
        titleRow.addView(text(captureStatusText(record.status), 12,
                "captured".equals(record.status) ? GREEN : MUTED, true));
        card.addView(titleRow);
        card.addView(text("取出时间：" + record.takenAt, 11, MUTED, false), lp(-1, 22));
        card.addView(text("来源：" + record.source, 11, MUTED, false), lp(-1, 22));
        if (record.expiresAt.length() > 0) {
            card.addView(text("自动删除：" + record.expiresAt, 11, MUTED, false), lp(-1, 22));
        }
        if (record.images.isEmpty()) {
            card.addView(text("当前没有可查看的照片，可能是摄像头不可用或抓拍已暂停。", 12, MUTED, false), lp(-1, 28));
        } else {
            for (String imagePath : record.images) {
                ImageView image = new ImageView(this);
                image.setScaleType(ImageView.ScaleType.CENTER_CROP);
                image.setBackground(shape(PALE, LINE, 14));
                card.addView(image, lp(-1, 190));
                loadImage(imagePath, image);
            }
        }
        Button delete = button("删除这条抓拍记录", false);
        delete.setOnClickListener(v -> confirmDeleteCapture(record.id));
        LinearLayout.LayoutParams deleteLp = lp(-1, 40);
        deleteLp.topMargin = dp(8);
        card.addView(delete, deleteLp);
    }

    private String captureStatusText(String status) {
        if ("captured".equals(status)) return "已抓拍";
        if ("failed".equals(status)) return "抓拍失败";
        if ("paused".equals(status)) return "已暂停";
        if ("pending".equals(status)) return "抓拍中";
        return status.isEmpty() ? "未知" : status;
    }

    private void addBottomNavigation() {
        final String[] labels = {"首页", "柜格", "记录", "抓拍", "我的"};
        final String[] icons = {"⌂", "▦", "☷", "▣", "♙"};
        LinearLayout nav = row();
        nav.setGravity(Gravity.CENTER);
        nav.setPadding(dp(6), dp(6), dp(6), dp(6));
        nav.setBackground(shape(Color.WHITE, LINE, 27));
        for (int i = 0; i < labels.length; i++) {
            final int tab = i;
            LinearLayout item = column();
            item.setGravity(Gravity.CENTER);
            item.setPadding(dp(3), dp(5), dp(3), dp(4));
            if (activeTab == i) item.setBackground(shape(PALE, 0, 21));
            TextView icon = text(icons[i], 22, activeTab == i ? TEAL_DARK : MUTED, false);
            icon.setGravity(Gravity.CENTER);
            item.addView(icon, lp(-1, 25));
            TextView label = text(labels[i], 11, activeTab == i ? TEAL_DARK : MUTED, activeTab == i);
            label.setGravity(Gravity.CENTER);
            item.addView(label, lp(-1, 18));
            item.setOnClickListener(v -> {
                openTab(tab);
            });
            nav.addView(item, new LinearLayout.LayoutParams(0, dp(62), 1));
        }
        LinearLayout.LayoutParams navLp = lp(-1, 76);
        navLp.leftMargin = dp(16);
        navLp.rightMargin = dp(16);
        navLp.bottomMargin = dp(11);
        root.addView(nav, navLp);
    }

    private void openTab(int tab) {
        activeTab = tab;
        render();
        if (tab == 2) loadHistory();
        if (tab == 3) loadCaptures();
    }

    private void addBox(int box) {
        LinearLayout card = column();
        card.setPadding(dp(15), dp(15), dp(15), dp(14));
        card.setBackground(shape(Color.WHITE, LINE, 18));
        LinearLayout.LayoutParams cardLp = lp(-1, -2);
        cardLp.topMargin = dp(12);
        content.addView(card, cardLp);

        LinearLayout titleRow = row();
        TextView title = text(String.format("%02d", box), 12, GREEN, true);
        title.setGravity(Gravity.CENTER);
        title.setBackground(shape(PALE, 0, 10));
        titleRow.addView(title, lp(38, 34));
        LinearLayout titleText = column();
        titleText.setPadding(dp(10), 0, 0, 0);
        titleText.addView(text(box + " 号格", 16, INK, true));
        titleText.addView(text("盒端柜格", 10, MUTED, false), lp(-2, 17));
        titleRow.addView(titleText, new LinearLayout.LayoutParams(0, -2, 1));
        card.addView(titleRow);

        List<InventoryRow> rows = new ArrayList<>();
        for (InventoryRow item : inventory) if (item.box == box) rows.add(item);
        LinearLayout stock = column();
        stock.setPadding(0, dp(12), 0, dp(12));
        if (rows.isEmpty()) {
            stock.addView(text("暂无库存", 13, MUTED, false));
        } else {
            for (InventoryRow item : rows) {
                LinearLayout itemRow = row();
                TextView name = text(item.name, 14, INK, true);
                itemRow.addView(name, new LinearLayout.LayoutParams(0, -2, 1));
                itemRow.addView(text("× " + item.quantity, 13, GREEN, true));
                stock.addView(itemRow);
                if (!item.time.isEmpty()) {
                    TextView time = text(item.time, 10, MUTED, false);
                    time.setPadding(0, dp(5), 0, 0);
                    stock.addView(time);
                }
            }
        }
        card.addView(stock);

        LinearLayout actions = row();
        Button take = button("− 取出", false);
        take.setOnClickListener(v -> showInventoryDialog(box, false));
        Button put = button("+ 存入", true);
        put.setOnClickListener(v -> showInventoryDialog(box, true));
        LinearLayout.LayoutParams actionLp = new LinearLayout.LayoutParams(0, dp(43), 1);
        actionLp.rightMargin = dp(7);
        actions.addView(take, actionLp);
        LinearLayout.LayoutParams putLp = new LinearLayout.LayoutParams(0, dp(43), 1);
        putLp.leftMargin = dp(7);
        actions.addView(put, putLp);
        card.addView(actions);

        LinearLayout doors = row();
        Button open = button("开门", false);
        open.setOnClickListener(v -> showDoorDialog(box, true));
        Button close = button("关门", false);
        close.setOnClickListener(v -> showDoorDialog(box, false));
        LinearLayout.LayoutParams doorLp = new LinearLayout.LayoutParams(0, dp(38), 1);
        doorLp.rightMargin = dp(7);
        doors.addView(open, doorLp);
        LinearLayout.LayoutParams closeLp = new LinearLayout.LayoutParams(0, dp(38), 1);
        closeLp.leftMargin = dp(7);
        doors.addView(close, closeLp);
        LinearLayout.LayoutParams doorsContainer = lp(-1, -2);
        doorsContainer.topMargin = dp(8);
        card.addView(doors, doorsContainer);
    }

    private Button button(String label, boolean primary) {
        Button button = new Button(this);
        button.setText(label);
        button.setTextSize(13);
        button.setAllCaps(false);
        button.setMinHeight(0);
        button.setMinimumHeight(0);
        button.setPadding(dp(8), 0, dp(8), 0);
        button.setTextColor(primary ? Color.WHITE : TEAL_DARK);
        button.setBackground(shape(primary ? GREEN : PALE, 0, 12));
        return button;
    }

    private void showAgentDialog() {
        EditText input = new EditText(this);
        input.setSingleLine(false);
        input.setMinLines(2);
        input.setHint("例如：我的钥匙在哪里？ 或 我要出门");
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        ImageView agentImage = new ImageView(this);
        agentImage.setImageResource(R.drawable.agent_mascot);
        agentImage.setScaleType(ImageView.ScaleType.FIT_CENTER);
        agentImage.setAdjustViewBounds(true);
        LinearLayout dialogBody = column();
        dialogBody.setPadding(dp(20), 0, dp(20), 0);
        dialogBody.addView(agentImage, lp(-1, 105));
        dialogBody.addView(input, lp(-1, -2));
        new AlertDialog.Builder(this)
                .setTitle("42Box Agent 助手")
                .setMessage("指令会先由电脑端 Agent 判断。查询不会开门，只有明确确认后才允许执行开门。")
                .setView(dialogBody)
                .setNegativeButton("取消", null)
                .setPositiveButton("发送", (dialog, which) -> {
                    String command = input.getText().toString().trim();
                    if (command.isEmpty()) {
                        showMessage("请输入一句话");
                        return;
                    }
                    JSONObject payload = new JSONObject();
                    try {
                        payload.put("text", command);
                    } catch (JSONException ignored) {
                    }
                    request(legacyApi ? "POST" : "POST", legacyApi ? "/command" : "/agent/command",
                            payload, response -> {
                                JSONObject result = (JSONObject) response;
                                String reply = result.optString("reply", result.optString("error", "电脑端没有返回文字结果"));
                                showMessage(reply);
                            });
                })
                .show();
    }

    private void loadHistory() {
        if (server.isEmpty()) {
            historySupported = false;
            historyMessage = "请先在“我的 → 服务器设置”填写电脑端地址。";
            if (activeTab == 2) render();
            return;
        }
        String path = legacyApi ? "/records" : "/agent/history?limit=200";
        requestOptional("GET", path, null, result -> {
            history.clear();
            if (!(result instanceof JSONObject)) {
                historySupported = false;
                historyMessage = "电脑端返回的历史记录格式无法识别。";
            } else {
                JSONObject object = (JSONObject) result;
                if (object.optBoolean("_unavailable", false)) {
                    historySupported = false;
                    historyMessage = "当前电脑服务器还没有开放存取历史接口，请更新电脑端后端。";
                } else {
                    JSONArray rows = object.optJSONArray("records");
                    if (rows == null) {
                        historySupported = false;
                        historyMessage = object.optString("error", "电脑端没有返回存取历史");
                    } else {
                        historySupported = true;
                        for (int i = 0; i < rows.length(); i++) {
                            JSONObject row = rows.optJSONObject(i);
                            if (row == null) continue;
                            history.add(new HistoryRow(
                                    row.optString("operation", ""),
                                    row.optInt("slot", row.optInt("box", 0)),
                                    row.optString("item", row.optString("name", "未命名物品")),
                                    row.optInt("quantity", 0),
                                    row.optString("time", row.optString("created_at", "")),
                                    row.optString("result", ""),
                                    row.optString("source", "")
                            ));
                        }
                        historyMessage = "存取历史已同步。";
                    }
                }
            }
            if (activeTab == 2) render();
        });
    }

    private void loadCaptures() {
        if (server.isEmpty()) {
            captureSupported = false;
            captureMessage = "请先在“我的 → 服务器设置”填写电脑端地址。";
            if (activeTab == 3) render();
            return;
        }
        String path = legacyApi ? "/face-records" : "/agent/photos";
        requestOptional("GET", path, null, result -> {
            captures.clear();
            if (!(result instanceof JSONObject)) {
                captureSupported = false;
                captureMessage = "电脑端返回的抓拍格式无法识别。";
            } else {
                JSONObject object = (JSONObject) result;
                if (object.optBoolean("_unavailable", false)) {
                    captureSupported = false;
                    captureMessage = "当前电脑服务器还没有开放抓拍接口，请更新电脑端后端。";
                } else {
                    JSONArray rows = object.optJSONArray("records");
                    JSONObject config = object.optJSONObject("config");
                    if (rows == null || config == null) {
                        captureSupported = false;
                        captureMessage = object.optString("error", "电脑端没有返回抓拍记录");
                    } else {
                        captureSupported = true;
                        captureEnabled = config.optBoolean("enabled", false);
                        captureRetentionDays = config.optInt("retention_days", 30);
                        for (int i = 0; i < rows.length(); i++) {
                            JSONObject row = rows.optJSONObject(i);
                            if (row == null) continue;
                            ArrayList<String> images = new ArrayList<>();
                            JSONArray imageRows = row.optJSONArray("images");
                            if (imageRows != null) {
                                for (int j = 0; j < imageRows.length(); j++) {
                                    String image = imageRows.optString(j, "");
                                    if (!image.isEmpty()) images.add(image);
                                }
                            }
                            captures.add(new CaptureRow(
                                    row.optString("id", ""),
                                    row.optInt("slot", 0),
                                    row.optString("item", "未命名物品"),
                                    row.optString("quantity", ""),
                                    row.optString("taken_at", row.optString("created_at", "")),
                                    row.optString("source", "电脑端"),
                                    row.optString("status", ""),
                                    row.optString("expires_at", ""),
                                    images
                            ));
                        }
                        captureMessage = "抓拍记录已同步，保存期限为 " + captureRetentionDays + " 天。";
                    }
                }
            }
            if (activeTab == 3) render();
        });
    }

    private void setCaptureEnabled(boolean enabled) {
        JSONObject payload = new JSONObject();
        try {
            payload.put("enabled", enabled);
        } catch (JSONException ignored) {
        }
        String path = legacyApi ? "/face-recording/config" : "/agent/photos/config";
        request("POST", path, payload, response -> {
            captureEnabled = enabled;
            showMessage(enabled ? "已恢复拍摄" : "已暂停拍摄");
            loadCaptures();
        });
    }

    private void confirmDeleteCapture(String recordId) {
        new AlertDialog.Builder(this)
                .setTitle("删除抓拍记录？")
                .setMessage("照片文件和关联记录都会从电脑端本地删除，删除后不能恢复。")
                .setNegativeButton("取消", null)
                .setPositiveButton("立即删除", (dialog, which) -> {
                    JSONObject payload = new JSONObject();
                    try {
                        payload.put("record_id", recordId);
                    } catch (JSONException ignored) {
                    }
                    String path = legacyApi ? "/face-records/delete" : "/agent/photos/delete";
                    request("POST", path, payload, response -> {
                        showMessage("抓拍记录已删除");
                        loadCaptures();
                    });
                })
                .show();
    }

    private void loadImage(String imagePath, ImageView target) {
        if (server.isEmpty()) return;
        final String targetUrl = imagePath.startsWith("http://") || imagePath.startsWith("https://")
                ? imagePath : server + imagePath;
        io.execute(() -> {
            HttpURLConnection connection = null;
            try {
                connection = (HttpURLConnection) new URL(targetUrl).openConnection();
                connection.setConnectTimeout(4000);
                connection.setReadTimeout(8000);
                connection.setRequestMethod("GET");
                connection.setRequestProperty("Accept", "image/jpeg");
                if (!legacyApi && !token.isEmpty()) {
                    connection.setRequestProperty("Authorization", "Bearer " + token);
                }
                int status = connection.getResponseCode();
                if (status < 200 || status >= 300) return;
                InputStream stream = connection.getInputStream();
                ByteArrayOutputStream output = new ByteArrayOutputStream();
                byte[] buffer = new byte[8192];
                int count;
                while ((count = stream.read(buffer)) >= 0) output.write(buffer, 0, count);
                stream.close();
                Bitmap bitmap = BitmapFactory.decodeByteArray(output.toByteArray(), 0, output.size());
                runOnUiThread(() -> {
                    if (bitmap != null) target.setImageBitmap(bitmap);
                });
            } catch (Exception ignored) {
            } finally {
                if (connection != null) connection.disconnect();
            }
        });
    }

    private void updateAlerts(JSONObject state) {
        JSONArray rows = state.optJSONArray("alerts");
        alerts.clear();
        alertsAvailable = rows != null;
        if (rows == null) return;
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            if (row != null) alerts.add(row.optString("message", "需要检查盒端状态"));
            else if (!rows.optString(i, "").isEmpty()) alerts.add(rows.optString(i));
        }
    }

    /** Read an optional synchronization endpoint without interrupting the user on older servers. */
    private void requestOptional(String method, String path, JSONObject payload, Success success) {
        if (busy || server.isEmpty() || (!legacyApi && token.isEmpty())) return;
        busy = true;
        final String base = server;
        io.execute(() -> {
            HttpURLConnection connection = null;
            try {
                connection = (HttpURLConnection) new URL(base + path).openConnection();
                connection.setConnectTimeout(4000);
                connection.setReadTimeout(8000);
                connection.setRequestMethod(method);
                connection.setRequestProperty("Accept", "application/json");
                if (!legacyApi && !token.isEmpty()) connection.setRequestProperty("Authorization", "Bearer " + token);
                if (payload != null) {
                    connection.setDoOutput(true);
                    connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                    try (OutputStream output = connection.getOutputStream()) {
                        output.write(payload.toString().getBytes(StandardCharsets.UTF_8));
                    }
                }
                int status = connection.getResponseCode();
                InputStream stream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
                StringBuilder body = new StringBuilder();
                if (stream != null) {
                    try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
                        String line;
                        while ((line = reader.readLine()) != null) body.append(line);
                    }
                }
                if (status < 200 || status >= 300) {
                    JSONObject unavailable = new JSONObject();
                    unavailable.put("_unavailable", true);
                    unavailable.put("error", body.length() > 0 ? body.toString() : "HTTP " + status);
                    runOnUiThread(() -> { busy = false; success.accept(unavailable); });
                    return;
                }
                Object parsed = body.length() > 0 && body.charAt(0) == '['
                        ? new JSONArray(body.toString()) : new JSONObject(body.toString());
                runOnUiThread(() -> { busy = false; success.accept(parsed); });
            } catch (Exception ignored) {
                JSONObject unavailable = new JSONObject();
                try {
                    unavailable.put("_unavailable", true);
                    unavailable.put("error", "可选同步接口暂时不可用");
                } catch (JSONException ignoredJson) { }
                runOnUiThread(() -> { busy = false; success.accept(unavailable); });
            } finally {
                if (connection != null) connection.disconnect();
            }
        });
    }

    private void showSettings() {
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint(legacyApi ? "http://电脑IP:8765" : "http://盒端IP:8134");
        input.setText(server);
        input.setSelectAllOnFocus(true);
        CheckBox legacyToggle = new CheckBox(this);
        legacyToggle.setText("使用 42Box 兼容接口（8765）");
        legacyToggle.setChecked(legacyApi);
        EditText tokenInput = new EditText(this);
        tokenInput.setSingleLine(true);
        tokenInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        tokenInput.setHint("AGENT_API_TOKEN（新版接口才需要）");
        tokenInput.setText(token);
        tokenInput.setEnabled(!legacyApi);
        legacyToggle.setOnCheckedChangeListener((button, checked) -> {
            input.setHint(checked ? "http://电脑IP:8765" : "http://盒端IP:8134");
            tokenInput.setEnabled(!checked);
        });
        LinearLayout box = column();
        box.setPadding(dp(20), dp(5), dp(20), dp(5));
        box.addView(input);
        box.addView(legacyToggle);
        box.addView(tokenInput);
        TextView help = text("旧版 42Box 接口使用电脑的 8765 端口；新版 Agent 接口使用 8134 端口和令牌。手机只管理，不直接连接 ESP32。", 12, MUTED, false);
        help.setPadding(0, dp(10), 0, 0);
        box.addView(help);
        new AlertDialog.Builder(this)
                .setTitle("42Box 服务器")
                .setView(box)
                .setNegativeButton("取消", null)
                .setNeutralButton("清除", (dialog, which) -> {
                    server = "";
                    token = "";
                    getPreferences(MODE_PRIVATE).edit().remove("server").remove("token").apply();
                    inventory.clear();
                    render();
                })
                .setPositiveButton("保存并连接", (dialog, which) -> {
                    String value = input.getText().toString().trim().replaceAll("/+$", "");
                    if (!value.startsWith("http://") && !value.startsWith("https://")) value = "http://" + value;
                    server = value;
                    token = tokenInput.getText().toString().trim();
                    legacyApi = legacyToggle.isChecked();
                    getPreferences(MODE_PRIVATE).edit().putString("server", server).putString("token", token).putBoolean("legacy_api", legacyApi).apply();
                    refresh();
                })
                .show();
    }

    private void showInventoryDialog(int box, boolean putAway) {
        LinearLayout fields = column();
        fields.setPadding(dp(20), 0, dp(20), 0);
        EditText name = new EditText(this);
        name.setSingleLine(true);
        name.setHint(putAway ? "物品名称" : "要取出的物品名称");
        fields.addView(name);
        EditText quantity = new EditText(this);
        quantity.setSingleLine(true);
        quantity.setInputType(InputType.TYPE_CLASS_NUMBER);
        quantity.setHint("数量");
        quantity.setText("1");
        fields.addView(quantity);
        new AlertDialog.Builder(this)
                .setTitle((putAway ? "存入" : "确认取出") + " · " + box + " 号格")
                .setMessage(putAway ? "库存会同步到电脑，并进入 CAM 的柜门指令队列。" : "请确认你已从柜格取出这些物品。")
                .setView(fields)
                .setNegativeButton("取消", null)
                .setPositiveButton(putAway ? "确认存入" : "确认取出", (dialog, which) -> {
                    String itemName = name.getText().toString().trim();
                    int amount;
                    try {
                        amount = Integer.parseInt(quantity.getText().toString().trim());
                    } catch (NumberFormatException e) {
                        showMessage("请输入有效数量");
                        return;
                    }
                    if (itemName.isEmpty() || amount < 1) {
                        showMessage("请填写物品名称和正数数量");
                        return;
                    }
                    JSONObject payload = new JSONObject();
                    try {
                        payload.put("event_id", "phone-" + UUID.randomUUID().toString().replace("-", ""));
                        payload.put("box", box);
                        payload.put("name", itemName);
                        payload.put("quantity", amount);
                        payload.put("status", putAway ? "in" : "out");
                        if (!putAway) payload.put("confirmed_by_user", true);
                    } catch (JSONException ignored) {
                    }
                    request("POST", legacyApi ? "/inventory" : "/agent/inventory", payload, response -> {
                         showMessage(putAway ? "已记录存入" : "已确认取出，并更新库存和取物记录");
                        refresh();
                    });
                })
                .show();
    }

    private void showDoorDialog(int box, boolean open) {
        String action = open ? "打开" : "关闭";
        new AlertDialog.Builder(this)
                .setTitle("确认" + action + " " + box + " 号格？")
                .setMessage("请求将发送到盒端。开门不会自动减少库存，实际门状态以盒端回包为准。")
                .setNegativeButton("取消", null)
                .setPositiveButton("确认" + action, (dialog, which) -> {
                    JSONObject payload = new JSONObject();
                    try {
                        if (legacyApi) {
                            JSONArray boxes = new JSONArray();
                            boxes.put(box);
                            payload.put("boxes", boxes);
                        } else {
                            payload.put("text", action + box + "号门");
                        }
                    } catch (JSONException ignored) { }
                    request("POST", legacyApi ? (open ? "/doors/open" : "/doors/close") : "/agent/command", payload, response -> {
                        JSONObject result = (JSONObject) response;
                        showMessage(result.optString("reply", legacyApi ? "指令已进入 42Box 兼容队列" : "命令已返回"));
                        refresh();
                    });
                })
                .show();
    }

    private void refresh() {
        if (server.isEmpty() || (!legacyApi && token.isEmpty())) {
            showSettings();
            return;
        }
        request("GET", legacyApi ? "/status" : "/agent/status", null, status -> {
            JSONObject state = (JSONObject) status;
            updateAlerts(state);
            request("GET", legacyApi ? "/inventory" : "/agent/inventory", null, response -> {
                inventory.clear();
                try {
                    JSONArray rows = (JSONArray) response;
                    for (int i = 0; i < rows.length(); i++) {
                        JSONObject item = rows.getJSONObject(i);
                        inventory.add(new InventoryRow(item.optInt("box"), item.optString("name"),
                                item.optInt("quantity"), item.optString("time")));
                    }
                } catch (JSONException e) {
                    showError("42Box 返回的库存格式无法识别");
                    return;
                }
                String mode = legacyApi ? "兼容接口 · " + state.optString("hardware_mode", "unknown") : state.optString("hardware_mode", "unknown");
                connectionLabel = "42Box 已连接 · " + mode;
                connectionColor = GREEN;
                render();
            }, true);
        }, true);
    }

    private interface Success {
        void accept(Object result);
    }

    private void request(String method, String path, JSONObject payload, Success success) {
        request(method, path, payload, success, false);
    }

    private void request(String method, String path, JSONObject payload, Success success, boolean topLevel) {
        if (busy) return;
        if (server.isEmpty() || (!legacyApi && token.isEmpty())) {
            showSettings();
            return;
        }
        busy = true;
        if (topLevel && connection != null) {
            connectionLabel = "正在连接盒端…";
            connectionColor = MUTED;
            connection.setText(connectionLabel);
        }
        final String base = server;
        io.execute(() -> {
            HttpURLConnection connection = null;
            boolean delivered = false;
            try {
                connection = (HttpURLConnection) new URL(base + path).openConnection();
                connection.setConnectTimeout(4000);
                connection.setReadTimeout(6000);
                connection.setRequestMethod(method);
                connection.setRequestProperty("Accept", "application/json");
                if (!legacyApi && !token.isEmpty()) connection.setRequestProperty("Authorization", "Bearer " + token);
                if (payload != null) {
                    connection.setDoOutput(true);
                    connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                    try (OutputStream output = connection.getOutputStream()) {
                        output.write(payload.toString().getBytes(StandardCharsets.UTF_8));
                    }
                }
                int status = connection.getResponseCode();
                InputStream stream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
                StringBuilder body = new StringBuilder();
                if (stream != null) {
                    try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
                        String line;
                        while ((line = reader.readLine()) != null) body.append(line);
                    }
                }
                if (status < 200 || status >= 300) {
                    JSONObject error;
                    try { error = new JSONObject(body.toString()); }
                    catch (JSONException ignored) { error = new JSONObject().put("error", "HTTP " + status); }
                    JSONObject finalError = error;
                    runOnUiThread(() -> showError(finalError.optString("error", "HTTP " + status)));
                    return;
                }
                String resultText = body.toString();
                Object parsed = resultText.startsWith("[") ? new JSONArray(resultText) : new JSONObject(resultText);
                delivered = true;
                runOnUiThread(() -> {
                    busy = false;
                    success.accept(parsed);
                });
            } catch (Exception e) {
                runOnUiThread(() -> showError("连接失败。确认 42Box 后端已启动，地址、接口模式和令牌设置正确。"));
            } finally {
                if (connection != null) connection.disconnect();
                if (!delivered) runOnUiThread(() -> busy = false);
            }
        });
    }

    private void showError(String message) {
        new AlertDialog.Builder(this).setTitle("没有完成").setMessage(message)
                .setPositiveButton("知道了", null).show();
        if (connection != null && "正在连接盒端…".contentEquals(connection.getText())) {
            connectionLabel = "盒端未连接";
            connectionColor = MUTED;
            connection.setText("盒端未连接");
            connection.setTextColor(MUTED);
        }
    }

    private void showMessage(String message) {
        new AlertDialog.Builder(this).setMessage(message).setPositiveButton("知道了", null).show();
    }

    private static class InventoryRow {
        final int box;
        final String name;
        final int quantity;
        final String time;

        InventoryRow(int box, String name, int quantity, String time) {
            this.box = box;
            this.name = name;
            this.quantity = quantity;
            this.time = time;
        }
    }

    private static class HistoryRow {
        final String operation;
        final int box;
        final String item;
        final int quantity;
        final String time;
        final String result;
        final String source;

        HistoryRow(String operation, int box, String item, int quantity, String time,
                   String result, String source) {
            this.operation = operation;
            this.box = box;
            this.item = item;
            this.quantity = quantity;
            this.time = time;
            this.result = result;
            this.source = source;
        }
    }

    private static class CaptureRow {
        final String id;
        final int slot;
        final String item;
        final String quantity;
        final String takenAt;
        final String source;
        final String status;
        final String expiresAt;
        final ArrayList<String> images;

        CaptureRow(String id, int slot, String item, String quantity, String takenAt,
                   String source, String status, String expiresAt, ArrayList<String> images) {
            this.id = id;
            this.slot = slot;
            this.item = item;
            this.quantity = quantity;
            this.takenAt = takenAt;
            this.source = source;
            this.status = status;
            this.expiresAt = expiresAt;
            this.images = images;
        }
    }
}
