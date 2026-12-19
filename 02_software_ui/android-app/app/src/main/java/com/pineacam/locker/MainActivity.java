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
import android.widget.EditText;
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
    private static final int INK = Color.rgb(32, 42, 39);
    private static final int MUTED = Color.rgb(112, 126, 119);
    private static final int GREEN = Color.rgb(38, 112, 76);
    private static final int PALE = Color.rgb(237, 245, 239);
    private static final int LINE = Color.rgb(228, 235, 229);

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
        render();
        if (!server.isEmpty() && !token.isEmpty()) refresh();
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
        root.setBackgroundColor(Color.rgb(249, 251, 249));
        setContentView(root);

        LinearLayout header = row();
        header.setPadding(dp(20), dp(17), dp(18), dp(14));
        TextView mark = text("▦", 23, GREEN, true);
        mark.setGravity(Gravity.CENTER);
        mark.setBackground(shape(PALE, 0, 11));
        header.addView(mark, lp(42, 42));
        LinearLayout brand = column();
        brand.setPadding(dp(11), 0, 0, 0);
        brand.addView(text("松果智能柜", 17, INK, true));
        TextView sub = text("手机管理端  ·  盒子为主", 9, MUTED, false);
        sub.setPadding(0, dp(5), 0, 0);
        brand.addView(sub);
        header.addView(brand, new LinearLayout.LayoutParams(0, -2, 1));
        Button settings = button("⚙", false);
        settings.setContentDescription("服务器设置");
        settings.setOnClickListener(v -> showSettings());
        header.addView(settings, lp(46, 42));
        root.addView(header);

        LinearLayout statusBar = row();
        statusBar.setPadding(dp(22), dp(9), dp(22), dp(9));
        statusBar.setBackgroundColor(Color.rgb(242, 246, 242));
        connection = text(connectionLabel, 12, connectionColor, false);
        statusBar.addView(connection, new LinearLayout.LayoutParams(0, -2, 1));
        Button refresh = button("刷新", false);
        refresh.setOnClickListener(v -> refresh());
        statusBar.addView(refresh);
        root.addView(statusBar);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(false);
        content = column();
        content.setPadding(dp(18), dp(20), dp(18), dp(20));
        scroll.addView(content);
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));

        TextView heading = text("柜格与库存", 24, INK, true);
        content.addView(heading);
        TextView hint = text("手机通过盒端 Agent 接口读取库存", 13, MUTED, false);
        hint.setPadding(0, dp(7), 0, dp(17));
        content.addView(hint);

        LinearLayout filters = row();
        filters.setGravity(Gravity.CENTER_VERTICAL);
        String[] labels = {"全部", "1号", "2号", "3号", "4号"};
        for (int i = 0; i < labels.length; i++) {
            final int box = i;
            Button filter = button(labels[i], selectedBox == i);
            filter.setOnClickListener(v -> {
                selectedBox = box;
                render();
            });
            LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, dp(39), 1);
            if (i > 0) p.leftMargin = dp(6);
            filters.addView(filter, p);
        }
        content.addView(filters);

        int start = selectedBox == 0 ? 1 : selectedBox;
        int end = selectedBox == 0 ? 4 : selectedBox;
        for (int box = start; box <= end; box++) addBox(box);

        LinearLayout note = column();
        note.setPadding(dp(14), dp(13), dp(14), dp(13));
        note.setBackground(shape(Color.rgb(255, 249, 232), 0, 8));
        note.addView(text("电脑需要保持运行", 13, Color.rgb(119, 91, 34), true));
        TextView detail = text("手机通过同一 Wi-Fi 连接电脑；CAM 从电脑队列读取柜门指令。", 11, Color.rgb(119, 91, 34), false);
        detail.setPadding(0, dp(6), 0, 0);
        note.addView(detail);
        LinearLayout.LayoutParams noteLp = lp(-1, -2);
        noteLp.topMargin = dp(5);
        content.addView(note, noteLp);

        footer = text(server.isEmpty() ? "在右上角设置电脑服务器地址" : server, 10, MUTED, false);
        footer.setGravity(Gravity.CENTER);
        footer.setPadding(dp(12), dp(13), dp(12), dp(13));
        root.addView(footer);
    }

    private void addBox(int box) {
        LinearLayout card = column();
        card.setPadding(dp(15), dp(15), dp(15), dp(14));
        card.setBackground(shape(Color.WHITE, LINE, 8));
        LinearLayout.LayoutParams cardLp = lp(-1, -2);
        cardLp.topMargin = dp(12);
        content.addView(card, cardLp);

        LinearLayout titleRow = row();
        TextView title = text(String.format("%02d", box), 12, GREEN, true);
        title.setGravity(Gravity.CENTER);
        title.setBackground(shape(PALE, 0, 8));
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
        button.setTextColor(primary ? Color.WHITE : GREEN);
        button.setBackground(shape(primary ? GREEN : PALE, 0, 8));
        return button;
    }

    private void showSettings() {
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint("http://盒端IP:8134");
        input.setText(server);
        input.setSelectAllOnFocus(true);
        EditText tokenInput = new EditText(this);
        tokenInput.setSingleLine(true);
        tokenInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        tokenInput.setHint("AGENT_API_TOKEN");
        tokenInput.setText(token);
        LinearLayout box = column();
        box.setPadding(dp(20), dp(5), dp(20), dp(5));
        box.addView(input);
        box.addView(tokenInput);
        TextView help = text("填写盒端 Agent 地址和令牌，例如 http://192.168.1.23:8134。手机只管理，不直接连接 ESP32。", 12, MUTED, false);
        help.setPadding(0, dp(10), 0, 0);
        box.addView(help);
        new AlertDialog.Builder(this)
                .setTitle("盒端服务器")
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
                    getPreferences(MODE_PRIVATE).edit().putString("server", server).putString("token", token).apply();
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
                    request("POST", "/agent/inventory", payload, response -> {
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
                    try { payload.put("text", action + box + "号门"); }
                    catch (JSONException ignored) { }
                    request("POST", "/agent/command", payload, response -> {
                        JSONObject result = (JSONObject) response;
                        showMessage(result.optString("reply", "命令已返回"));
                        refresh();
                    });
                })
                .show();
    }

    private void refresh() {
        if (server.isEmpty() || token.isEmpty()) {
            showSettings();
            return;
        }
        request("GET", "/agent/status", null, status -> {
            JSONObject state = (JSONObject) status;
            request("GET", "/agent/inventory", null, response -> {
                inventory.clear();
                try {
                    JSONArray rows = (JSONArray) response;
                    for (int i = 0; i < rows.length(); i++) {
                        JSONObject item = rows.getJSONObject(i);
                        inventory.add(new InventoryRow(item.optInt("box"), item.optString("name"),
                                item.optInt("quantity"), item.optString("time")));
                    }
                } catch (JSONException e) {
                    showError("盒端返回的库存格式无法识别");
                    return;
                }
                connectionLabel = "盒端已连接 · " + state.optString("hardware_mode", "unknown");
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
        if (server.isEmpty() || token.isEmpty()) {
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
                connection.setRequestProperty("Authorization", "Bearer " + token);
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
                runOnUiThread(() -> showError("连接失败。确认盒端后端已启动，地址和令牌正确。"));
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
