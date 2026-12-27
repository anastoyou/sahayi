package com.sahayi.phone;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.google.zxing.integration.android.IntentIntegrator;
import com.google.zxing.integration.android.IntentResult;

import java.util.Arrays;
import java.util.regex.Pattern;

/**
 * Scans the QR code that Sahayi shows on the PC, then opens the interface that the PC
 * serves through its temporary address. All the work happens on the PC.
 */
public class MainActivity extends Activity {
    private static final Pattern CODE =
            Pattern.compile("https://[a-z0-9-]+\\.trycloudflare\\.com/#[A-Za-z0-9_-]{20,100}");
    private static final String ADDRESS = "address";
    private static final int MICROPHONE = 1;
    private static final int RETRIES = 6;
    private static final int RETRY_MS = 2500;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private SharedPreferences saved;
    private WebView web;
    private LinearLayout start;
    private TextView message;
    private Button scan;
    private Button retry;
    private String target = "";
    private int failures;
    private boolean failed;
    private boolean gaveUp;
    private PermissionRequest waitingForMicrophone;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        saved = getPreferences(MODE_PRIVATE);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(getColor(R.color.background));
        web = createWeb();
        start = createStart();
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        root.addView(start, new FrameLayout.LayoutParams(-1, -1));
        keepClearOfSystemBars(root);
        setContentView(root);

        String address = saved.getString(ADDRESS, "");
        if (address.isEmpty()) {
            showStart("Open Sahayi on your PC and scan the QR code it shows.", false);
        } else {
            open(address);
        }
    }

    // Views

    private WebView createWeb() {
        WebView view = new WebView(this);
        view.setBackgroundColor(getColor(R.color.background));
        WebSettings settings = view.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setUserAgentString(settings.getUserAgentString() + " SahayiPhone/1.0");
        view.setWebViewClient(new Pages());
        view.setWebChromeClient(new Microphone());
        return view;
    }

    private LinearLayout createStart() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setBackgroundColor(getColor(R.color.background));
        int space = dp(24);
        box.setPadding(space, space, space, space);

        TextView title = new TextView(this);
        title.setText("Sahayi");
        title.setTextSize(30);
        title.setTextColor(Color.WHITE);
        box.addView(title, wrap(0));

        message = new TextView(this);
        message.setTextSize(16);
        message.setGravity(Gravity.CENTER);
        message.setTextColor(0xFFA2ADA8);
        message.setMaxWidth(dp(320));
        box.addView(message, wrap(12));

        scan = new Button(this);
        scan.setText("Scan the QR code");
        scan.setAllCaps(false);
        scan.setTextSize(17);
        scan.setTextColor(0xFF10201B);
        scan.setBackgroundTintList(ColorStateList.valueOf(getColor(R.color.accent)));
        scan.setOnClickListener(view -> scan());
        box.addView(scan, wrap(24));

        retry = new Button(this, null, android.R.attr.borderlessButtonStyle);
        retry.setText("Try again");
        retry.setAllCaps(false);
        retry.setTextSize(16);
        retry.setOnClickListener(view -> open(saved.getString(ADDRESS, "")));
        box.addView(retry, wrap(8));
        return box;
    }

    private LinearLayout.LayoutParams wrap(int top) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-2, -2);
        params.topMargin = dp(top);
        return params;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private void keepClearOfSystemBars(ViewGroup root) {
        if (Build.VERSION.SDK_INT < 30) {
            return;  // Older versions already keep the bars and keyboard outside
        }
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return WindowInsets.CONSUMED;
        });
    }

    private void showStart(String text, boolean canRetry) {
        message.setText(text);
        scan.setVisibility(View.VISIBLE);
        retry.setVisibility(canRetry ? View.VISIBLE : View.GONE);
        start.setVisibility(View.VISIBLE);
    }

    // Connection

    private void scan() {
        handler.removeCallbacksAndMessages(null);
        new IntentIntegrator(this)
                .setDesiredBarcodeFormats(IntentIntegrator.QR_CODE)
                .setPrompt("Point at the QR code in Sahayi on your PC")
                .setBeepEnabled(false)
                .setOrientationLocked(false)
                .initiateScan();
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        IntentResult code = IntentIntegrator.parseActivityResult(request, result, data);
        if (code == null) {
            super.onActivityResult(request, result, data);
        } else if (code.getContents() != null) {
            if (CODE.matcher(code.getContents()).matches()) {
                open(code.getContents());
            } else {
                showStart("That is not a Sahayi QR code. Open Sahayi on your PC and scan "
                        + "the code it shows.", false);
            }
        }
    }

    private void open(String address) {
        failures = 0;
        gaveUp = false;
        target = address;
        message.setText("Connecting to your PC…");
        scan.setVisibility(View.GONE);
        retry.setVisibility(View.GONE);
        start.setVisibility(View.VISIBLE);
        load();
    }

    private void load() {
        failed = false;
        // A different page first, because a change after # alone would not load anything.
        web.loadUrl("about:blank");
        web.loadUrl(target);
    }

    private void loadFailed() {
        if (failed) {
            return;
        }
        failed = true;
        start.setVisibility(View.VISIBLE);
        failures++;
        if (failures < RETRIES) {
            handler.postDelayed(this::load, RETRY_MS);
        } else {
            gaveUp = true;
            showStart("Your PC did not answer. Check that it is on and Sahayi is running. "
                    + "If Sahayi was restarted, scan its new QR code.", true);
        }
    }

    private static String origin(Uri uri) {
        return uri.getScheme() + "://" + uri.getHost() + "/";
    }

    private boolean isPc(Uri uri) {
        return !target.isEmpty() && origin(uri).equals(origin(Uri.parse(target)));
    }

    private class Pages extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (isPc(uri)) {
                return false;
            }
            if ("sahayi".equals(uri.getScheme())) {
                scan();
            } else if ("https".equals(uri.getScheme()) && request.hasGesture()) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (ActivityNotFoundException ignored) {
                    // No browser is installed
                }
            }
            return true;
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request,
                                    WebResourceError error) {
            if (request.isForMainFrame()) {
                loadFailed();
            }
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request,
                                        WebResourceResponse response) {
            if (request.isForMainFrame()) {
                loadFailed();
            }
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (failed || !isPc(Uri.parse(url))) {
                return;
            }
            // The code after # works only once. The page keeps its own access from here.
            target = origin(Uri.parse(url));
            saved.edit().putString(ADDRESS, target).apply();
            view.clearHistory();
            start.setVisibility(View.GONE);
        }
    }

    // Microphone

    private class Microphone extends WebChromeClient {
        @Override
        public void onPermissionRequest(PermissionRequest request) {
            boolean onlySound = Arrays.equals(request.getResources(),
                    new String[] {PermissionRequest.RESOURCE_AUDIO_CAPTURE});
            if (!onlySound || !isPc(request.getOrigin())) {
                request.deny();
            } else if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                    == PackageManager.PERMISSION_GRANTED) {
                request.grant(request.getResources());
            } else {
                waitingForMicrophone = request;
                requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, MICROPHONE);
            }
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] names, int[] results) {
        if (code != MICROPHONE || waitingForMicrophone == null) {
            return;
        }
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            waitingForMicrophone.grant(waitingForMicrophone.getResources());
        } else {
            waitingForMicrophone.deny();
        }
        waitingForMicrophone = null;
    }

    // Life cycle

    @Override
    protected void onResume() {
        super.onResume();
        if (gaveUp) {
            open(saved.getString(ADDRESS, ""));  // The PC may be reachable again
        }
    }

    @Override
    public void onBackPressed() {
        moveTaskToBack(true);  // Keep the connection, like other chat apps
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        web.destroy();
        super.onDestroy();
    }
}
