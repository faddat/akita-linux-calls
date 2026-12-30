// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/** Layout primitives shared by the setup, connection and message screens. */
final class ViewKit {
    static final int INK = 0xff071a24, WHITE = 0xfff1f7ff, MUTED = 0xffabc3d5;
    static final int JADE = 0xff49e1af, ERROR = 0xffffb2a9, LINE = 0xff2a4256;
    static final int PANEL = 0xff13283b, DARK = 0xff0b1929, SECONDARY = 0xff20394d;

    private final Activity activity;
    final LinearLayout page;

    @SuppressWarnings("deprecation")
    ViewKit(Activity activity) {
        this.activity = activity;
        FrameLayout canvas = new FrameLayout(activity) {
            @Override protected void onMeasure(int widthSpec, int heightSpec) {
                int available = MeasureSpec.getSize(widthSpec) - getPaddingLeft() - getPaddingRight();
                if (available > 0 && getChildCount() > 0)
                    getChildAt(0).getLayoutParams().width = Math.min(available, dp(620));
                super.onMeasure(widthSpec, heightSpec);
            }
        };
        canvas.setBackground(new GradientDrawable(GradientDrawable.Orientation.TL_BR,
                new int[]{0xff0e2636, 0xff091525, 0xff0b1929}));
        canvas.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        if (Build.VERSION.SDK_INT >= 29)
            canvas.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
        if (Build.VERSION.SDK_INT >= 30) {
            activity.getWindow().setDecorFitsSystemWindows(false);
            canvas.setOnApplyWindowInsetsListener((v, insets) -> {
                android.graphics.Insets area = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(area.left, area.top, area.right, area.bottom);
                return insets;
            });
        }
        page = column();
        page.setPadding(dp(18), dp(12), dp(18), dp(10));
        canvas.addView(page, new FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT, Gravity.CENTER));
        activity.setContentView(canvas);
    }

    int dp(int points) {
        return Math.round(points * activity.getResources().getDisplayMetrics().density);
    }

    LinearLayout column() {
        LinearLayout v = new LinearLayout(activity);
        v.setOrientation(LinearLayout.VERTICAL);
        return v;
    }

    LinearLayout row() {
        LinearLayout v = new LinearLayout(activity);
        v.setGravity(Gravity.CENTER_VERTICAL);
        return v;
    }

    <T extends View> T add(LinearLayout parent, T child, int top) {
        return add(parent, child, MATCH_PARENT, WRAP_CONTENT, 0, top, 0);
    }

    <T extends View> T add(LinearLayout parent, T child, int w, int h, float weight, int top, int start) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(w, h, weight);
        lp.topMargin = dp(top);
        lp.setMarginStart(dp(start));
        parent.addView(child, lp);
        return child;
    }

    GradientDrawable shape(int fill, int radius, int border) {
        GradientDrawable box = new GradientDrawable();
        box.setColor(fill);
        box.setCornerRadius(dp(radius));
        if (border != 0) box.setStroke(dp(1), border);
        return box;
    }

    LinearLayout card(LinearLayout parent) {
        LinearLayout box = add(parent, column(), 16);
        box.setPadding(dp(16), dp(16), dp(16), dp(16));
        box.setBackground(shape(PANEL, 20, LINE));
        return box;
    }

    TextView label(String value, int size, int color, boolean bold) {
        TextView view = new TextView(activity);
        view.setText(value);
        view.setTextColor(color);
        view.setTextSize(size);
        if (bold) view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        view.setIncludeFontPadding(false);
        view.setLineSpacing(dp(2), 1);
        view.setSaveEnabled(false);
        return view;
    }

    TextView note(LinearLayout box, String value, int top) {
        return add(box, label(value, 15, MUTED, false), top);
    }

    Button button(String value, boolean primary, View.OnClickListener action) {
        Button view = new Button(activity);
        view.setText(value);
        view.setAllCaps(false);
        view.setTextSize(15);
        view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        view.setMinHeight(dp(48));
        view.setMinimumHeight(dp(48));
        view.setMinWidth(0);
        view.setMinimumWidth(0);
        view.setPadding(dp(14), dp(10), dp(14), dp(10));
        view.setStateListAnimator(null);
        view.setTextColor(primary ? INK : WHITE);
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(0x33ffffff),
                shape(primary ? JADE : SECONDARY, 15, 0), null));
        view.setOnClickListener(v -> {
            // A queued tap from a replaced request or profile must never act on a new one.
            if (v.isAttachedToWindow()) action.onClick(v);
        });
        return view;
    }

    EditText field(String hint, boolean message) {
        EditText box = new EditText(activity);
        box.setHint(hint);
        box.setTextColor(WHITE);
        box.setHintTextColor(MUTED);
        box.setTextSize(16);
        box.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                | (message ? InputType.TYPE_TEXT_FLAG_MULTI_LINE : InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD));
        box.setTypeface(Typeface.DEFAULT);
        box.setImeOptions(EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
                | EditorInfo.IME_FLAG_NO_EXTRACT_UI | (message ? EditorInfo.IME_ACTION_NONE : EditorInfo.IME_ACTION_GO));
        box.setMinHeight(dp(50));
        box.setMaxLines(message ? 4 : 1);
        box.setHorizontallyScrolling(!message);
        box.setPadding(dp(14), dp(12), dp(14), dp(12));
        box.setBackground(shape(DARK, 15, LINE));
        box.setSaveEnabled(false);
        return box;
    }

    LinearLayout content(ScrollView scroll) {
        LinearLayout body = column();
        body.setPadding(0, dp(2), 0, dp(20));
        scroll.setVerticalScrollBarEnabled(false);
        scroll.addView(body, new ScrollView.LayoutParams(MATCH_PARENT, WRAP_CONTENT));
        add(page, scroll, MATCH_PARENT, 0, 1, 10, 0);
        return body;
    }

    LinearLayout body() {
        return content(new ScrollView(activity));
    }
}
