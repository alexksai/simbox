package org.simbox.offlineexpenses;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

/** Pure Java state machine shared by the Android activity and Linux JVM tests. */
final class ExpenseState {
    static final String PENDING = "pending";
    static final String ACKED = "acked";
    private ExpenseState() { }

    static String normalize(String row) {
        String[] parts = row.split("\\|", -1);
        return parts.length == 4 ? row + "|" + PENDING : row;
    }

    static List<String> reconnect(List<String> input, String variant, String previousVariant) {
        List<String> rows = new ArrayList<>(input);
        if ("broken".equals(variant) && "old".equals(previousVariant)) {
            for (Iterator<String> it = rows.iterator(); it.hasNext();) {
                if (it.next().startsWith("e-lunch|")) it.remove();
            }
        }
        return rows;
    }

    static boolean isAcked(String row) {
        String[] parts = row.split("\\|", -1);
        return parts.length > 4 && ACKED.equals(parts[4]);
    }

    static String acknowledged(String row) {
        String[] parts = normalize(row).split("\\|", -1);
        return parts[0] + "|" + parts[1] + "|" + parts[2] + "|" + parts[3] + "|" + ACKED;
    }
}
