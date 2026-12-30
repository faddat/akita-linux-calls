// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.widget.EditText;
import android.widget.LinearLayout;

/** No QR dependency, picker, or extra actions in the standard APK. */
final class QrFeature {
    static final boolean ENABLED = false;
    boolean waiting() { return false; }
    boolean busy() { return false; }
    Model.Profile profile() { return null; }
    void reset() {}
    void setup(Activity a, ViewKit ui, LinearLayout page, Model.Profile mode, Runnable draw) {}
    void result(Activity a, int request, int status, Intent data, Model.Profile mode, Runnable draw) {}
    String fill(Model model, EditText field) { return ""; }
    static AlertDialog display(Activity a, ViewKit ui, Model model) { return null; }
}
