package org.simbox.offlineexpenses;

import android.app.Activity;
import android.os.Bundle;
import android.graphics.Color;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Offline-first fixture. Rows are persisted locally and retained as sync history. */
public final class Expenses extends Activity {
    private static final String PREFS = "expenses";
    private static final String ROWS = "rows";
    private static final String LAST_VARIANT = "last_variant";
    private static final String INITIALIZED = "initialized";
    private final List<String> rows = new ArrayList<>();
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private TextView listing;
    private TextView status;
    private String variant;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        variant = readVariant();
        loadRows();
        seedRows();
        render();
    }

    @Override protected void onDestroy() {
        io.shutdownNow();
        super.onDestroy();
    }

    private String readVariant() {
        try (InputStream in = getAssets().open("fixture.txt");
             BufferedReader reader = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.startsWith("variant=")) return line.substring(8);
            }
        } catch (Exception ignored) { }
        return "fixed";
    }

    private void loadRows() {
        String saved = getSharedPreferences(PREFS, MODE_PRIVATE).getString(ROWS, "");
        if (!saved.isEmpty()) {
            for (String row : saved.split("\\n")) if (!row.isEmpty()) rows.add(row);
        }
    }

    private void seedRows() {
        String previous = getSharedPreferences(PREFS, MODE_PRIVATE).getString(LAST_VARIANT, "");
        if (!getSharedPreferences(PREFS, MODE_PRIVATE).getBoolean(INITIALIZED, false)) {
            rows.add("e-coffee|coffee|4.50|EUR");
            rows.add("e-lunch|lunch|12.00|EUR");
        }
        if ("broken".equals(variant) && "old".equals(previous)) {
            rows.remove("e-lunch|lunch|12.00|EUR");
        }
        persist();
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(LAST_VARIANT, variant).putBoolean(INITIALIZED, true).commit();
    }

    private void persist() {
        StringBuilder value = new StringBuilder();
        for (String row : rows) {
            if (value.length() > 0) value.append('\n');
            value.append(row);
        }
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(ROWS, value.toString()).commit();
    }

    private void render() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(32, 28, 32, 28);
        TextView title = new TextView(this);
        title.setText("Offline Expenses (" + variant + ")");
        title.setTextSize(24);
        title.setTextColor(Color.rgb(25, 35, 55));
        listing = new TextView(this);
        listing.setTextSize(18);
        listing.setPadding(0, 24, 0, 24);
        Button retry = new Button(this);
        retry.setText("Reconnect and sync");
        retry.setOnClickListener(v -> sync());
        status = new TextView(this);
        status.setText("Pending locally");
        root.addView(title); root.addView(listing); root.addView(retry); root.addView(status);
        setContentView(root);
        updateListing();
    }

    private void updateListing() {
        StringBuilder text = new StringBuilder();
        for (String row : rows) {
            String[] parts = row.split("\\|", -1);
            if (parts.length == 4) text.append(parts[1]).append("  ").append(parts[2]).append(' ').append(parts[3]).append('\n');
        }
        listing.setText(text.toString());
    }

    private void sync() {
        status.setText("Syncing…");
        io.execute(() -> {
            int sent = 0;
            for (String row : new ArrayList<>(rows)) {
                String[] parts = row.split("\\|", -1);
                if (parts.length != 4 || !post(parts)) break;
                sent++;
            }
            final int count = sent;
            final int total = rows.size();
            runOnUiThread(() -> {
                if (count == 0) status.setText("Sync failed, still pending");
                else if (count < total) status.setText("Partial sync: " + count + " of " + total + " sent, remaining pending");
                else status.setText("Synced " + count + " expense(s), history retained");
            });
        });
    }

    private boolean post(String[] parts) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL("http://127.0.0.1:8765/expenses").openConnection();
            connection.setConnectTimeout(1500); connection.setReadTimeout(1500); connection.setRequestMethod("POST"); connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", "application/json");
            String body = "{\"id\":\"" + parts[0] + "\",\"description\":\"" + parts[1] + "\",\"amount\":" + parts[2] + ",\"currency\":\"" + parts[3] + "\"}";
            byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
            connection.setFixedLengthStreamingMode(bytes.length);
            try (java.io.OutputStream out = connection.getOutputStream()) { out.write(bytes); }
            int code = connection.getResponseCode();
            return code == 200 || code == 201;
        } catch (Exception ignored) {
            return false;
        } finally {
            if (connection != null) connection.disconnect();
        }
    }
}
