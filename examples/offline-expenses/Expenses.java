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
    private static final String PENDING = "pending";
    private static final String ACKED = "acked";
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private TextView listing;
    private TextView status;
    private String variant;
    private String previousVariant;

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
        previousVariant = getSharedPreferences(PREFS, MODE_PRIVATE).getString(LAST_VARIANT, "");
        if (rows.isEmpty() && !getSharedPreferences(PREFS, MODE_PRIVATE).getBoolean(INITIALIZED, false)) {
            rows.add("e-coffee|coffee|4.50|EUR|pending");
            rows.add("e-lunch|lunch|12.00|EUR|pending");
        }
        // Upgrade is deliberately non-destructive. The broken release demonstrates the
        // historical bug at reconnect, after the old data has already been retained.
        persistRows(variant);
    }

    private void persistRows(String nextVariant) {
        StringBuilder value = new StringBuilder();
        for (String row : rows) {
            if (value.length() > 0) value.append('\n');
            value.append(normalize(row));
        }
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(ROWS, value.toString())
                .putString(LAST_VARIANT, nextVariant).putBoolean(INITIALIZED, true).commit();
    }

    private String normalize(String row) {
        String[] parts = row.split("\\|", -1);
        return ExpenseState.normalize(row);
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
            if (parts.length >= 4) text.append(parts[1]).append("  ").append(parts[2]).append(' ').append(parts[3]).append(" [").append(parts.length > 4 ? parts[4] : "pending").append("]\n");
        }
        listing.setText(text.toString());
    }

    private void sync() {
        status.setText("Syncing…");
        io.execute(() -> {
            int sent = 0;
            // The old-to-broken defect occurs only when reconnecting, never while
            // launching or restarting. All other upgrade paths retain both records.
            if ("broken".equals(variant) && "old".equals(previousVariant)) {
                List<String> retained = ExpenseState.reconnect(rows, variant, previousVariant);
                rows.clear();
                rows.addAll(retained);
                persistRows(variant);
            }
            for (int i = 0; i < rows.size(); i++) {
                String row = rows.get(i);
                String[] parts = row.split("\\|", -1);
                if (parts.length < 5 || ExpenseState.isAcked(row)) continue;
                if (!ExpenseClient.post(8765, new String[] {parts[0], parts[1], parts[2], parts[3]})) break;
                rows.set(i, ExpenseState.acknowledged(row));
                persistRows(variant);
                updateListing();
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
}
