package com.pineacam.locker;

import android.app.Activity;
import android.app.AlertDialog;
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
        mascot.setImageResource(R.drawable.pinecone_mascot_v1);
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
            activeTab = 2;
            render();
        });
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
        addInfoCard("历史记录接口", legacyApi ? "旧版 8765 接口只同步库存和柜门队列；完整存取历史请在电脑端 42Box 页面查看。" : "当前 APK 已连接库存接口；盒端历史记录接口接通后会在这里显示完整时间线。", legacyApi ? "电脑端查看" : "待盒端提供历史数据");
    }

    private void renderCapturePage() {
        TextView heading = text("取物抓拍", 26, NAVY, true);
        content.addView(heading);
        TextView hint = text("照片由盒端在确认取出后保存，手机只查看记录。", 14, MUTED, false);
        LinearLayout.LayoutParams hintLp = lp(-1, -2);
        hintLp.topMargin = dp(8);
        hintLp.bottomMargin = dp(18);
        content.addView(hint, hintLp);
        addInfoCard("本地照片记录", legacyApi ? "旧版 8765 接口不提供照片列表；取物照片仍由电脑端 42Box 后端本地保存和清理。" : "当前后端负责抓拍、30 天自动清理和手动删除；本页面会在抓拍接口接通后显示照片。", "不做人脸身份识别");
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
                activeTab = tab;
                render();
            });
            nav.addView(item, new LinearLayout.LayoutParams(0, dp(62), 1));
        }
        LinearLayout.LayoutParams navLp = lp(-1, 76);
        navLp.leftMargin = dp(16);
        navLp.rightMargin = dp(16);
        navLp.bottomMargin = dp(11);
        root.addView(nav, navLp);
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
        request("GET", legacyApi ? "/health" : "/agent/status", null, status -> {
            JSONObject state = (JSONObject) status;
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
}
