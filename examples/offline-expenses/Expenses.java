package org.simbox.offlineexpenses;

import android.app.Activity;
import android.os.Bundle;
import android.os.StrictMode;
import android.graphics.Color;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/** Offline-first fixture. Each row is persisted in app-private SharedPreferences. */
public final class Expenses extends Activity {
    private static final String PREFS = "expenses";
    private static final String ROWS = "rows";
    private final List<String> rows = new ArrayList<>();
    private TextView listing;
    private TextView status;
    private String variant;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        StrictMode.setThreadPolicy(new StrictMode.ThreadPolicy.Builder().permitAll().build());
        variant = readVariant();
        loadRows();
        seedRows();
        render();
    }

    private String readVariant() {
        try (InputStream in = getAssets().open("fixture.txt");
             BufferedReader reader = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) if (line.startsWith("variant=")) return line.substring(8);
        } catch (Exception ignored) { }
        return "fixed";
    }

    private void loadRows() {
        String saved = getSharedPreferences(PREFS, MODE_PRIVATE).getString(ROWS, "");
        if (!saved.isEmpty()) for (String row : saved.split("\\n")) if (!row.isEmpty()) rows.add(row);
    }

    private void seedRows() {
        if (!rows.isEmpty()) return;
        rows.add("e-coffee|coffee|4.50|EUR");
        if (!"broken".equals(variant)) rows.add("e-lunch|lunch|12.00|EUR");
        persist();
    }

    private void persist() {
        StringBuilder value = new StringBuilder();
        for (String row : rows) { if (value.length() > 0) value.append('\n'); value.append(row); }
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(ROWS, value.toString()).commit();
    }

    private void render() {
        LinearLayout root = new LinearLayout(this); root.setOrientation(LinearLayout.VERTICAL); root.setPadding(32, 28, 32, 28);
        TextView title = new TextView(this); title.setText("Offline Expenses (" + variant + ")"); title.setTextSize(24); title.setTextColor(Color.rgb(25,35,55));
        listing = new TextView(this); listing.setTextSize(18); listing.setPadding(0, 24, 0, 24);
        Button retry = new Button(this); retry.setText("Reconnect and sync"); retry.setOnClickListener(v -> sync());
        status = new TextView(this); status.setText("Pending locally");
        root.addView(title); root.addView(listing); root.addView(retry); root.addView(status); setContentView(root); updateListing();
    }

    private void updateListing() { StringBuilder text = new StringBuilder(); for (String row : rows) { String[] p = row.split("\\|", -1); if (p.length == 4) text.append(p[1]).append("  ").append(p[2]).append(' ').append(p[3]).append("\\n"); } listing.setText(text.toString()); }

    private void sync() {
        int sent = 0;
        for (String row : new ArrayList<>(rows)) {
            String[] p = row.split("\\|", -1); if (p.length != 4) continue;
            try {
                HttpURLConnection connection = (HttpURLConnection) new URL("http://127.0.0.1:8765/expenses").openConnection();
                connection.setConnectTimeout(1500); connection.setReadTimeout(1500); connection.setRequestMethod("POST"); connection.setDoOutput(true); connection.setRequestProperty("Content-Type", "application/json");
                String body = "{\"id\":\"" + p[0] + "\",\"description\":\"" + p[1] + "\",\"amount\":" + p[2] + ",\"currency\":\"" + p[3] + "\"}";
                byte[] bytes = body.getBytes(StandardCharsets.UTF_8); connection.setFixedLengthStreamingMode(bytes.length); try (OutputStream out = connection.getOutputStream()) { out.write(bytes); }
                int code = connection.getResponseCode(); connection.disconnect();
                if (code == 200 || code == 201) { rows.remove(row); sent++; }
            } catch (Exception ignored) { break; }
        }
        persist(); updateListing(); status.setText(sent == 0 ? "Sync failed, still pending" : "Synced " + sent + " expense(s)");
    }
}
