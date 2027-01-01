package app.nrlmatchprep;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.drawable.ColorDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;

/** Shows the files in assets/site, which `manage.py preview` wrote, and passes the app's questions on to NRL.com. */
public class MainActivity extends Activity {
    // Android keeps this name for apps' own files. A web address, not file://, is what lets the page start a worker.
    private static final String HOST = "appassets.androidplatform.net";
    private static final String HOME = "https://" + HOST + "/index.html";
    private static final int OLDEST_WEBVIEW = 123; // the first with light-dark(), which gives every colour in style.css
    private static final int PICK_FILE = 1;
    // The only sites the app may ask, for new data. A page cannot ask them itself, because they do not answer other sites' pages.
    private static final List<String> SOURCES = Arrays.asList("www.nrl.com", "archive-api.open-meteo.com");
    private static final String WHO = "nrl-stats-app/1.0"; // the app's own name, the same as WHO in nrlcom.py
    private static final long PAUSE = 600; // milliseconds between questions, to go easy on them
    private static final int PATIENCE = 30_000; // milliseconds
    private static final Object TURN = new Object();
    private static long lastAsked;

    private FrameLayout frame;
    private WebView web;
    private ValueCallback<Uri[]> picked;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        frame = new FrameLayout(this);
        frame.setBackgroundColor(getColor(R.color.page));
        // From Android 15 an app draws under the status bar, the buttons and the camera hole unless it keeps clear of them.
        frame.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return WindowInsets.CONSUMED;
            }
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets.consumeSystemWindowInsets();
        });
        setContentView(frame);
        if (webViewVersion() < OLDEST_WEBVIEW) {
            askForUpdate();
            return;
        }
        web = new WebView(this);
        web.setBackgroundColor(Color.TRANSPARENT); // no white flash before the first page
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true); // your team, light mode and tagged matches
        settings.setAllowFileAccess(false);
        web.addJavascriptInterface(new Phone(), "Phone");
        web.setWebViewClient(new Pages());
        web.setWebChromeClient(new FilePicker());
        frame.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        if (state == null || web.restoreState(state) == null) web.loadUrl(HOME);
    }

    private static int webViewVersion() {
        PackageInfo found = WebView.getCurrentWebViewPackage();
        try {
            return found == null ? 0 : Integer.parseInt(found.versionName.split("\\.")[0]);
        } catch (NumberFormatException unusual) {
            return OLDEST_WEBVIEW; // another maker's numbering, so try it
        }
    }

    private void askForUpdate() {
        TextView words = new TextView(this);
        words.setText("This phone's web viewer is too old to show the app. Update \"Android System WebView\" and Chrome in the Play Store, then open the app again.");
        words.setTextColor(getColor(R.color.old_browser_text));
        words.setTextSize(17);
        words.setGravity(Gravity.CENTER);
        int space = Math.round(32 * getResources().getDisplayMetrics().density);
        words.setPadding(space, space, space, space);
        frame.addView(words);
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        if (web != null) web.saveState(state);
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            frame.removeView(web);
            web.destroy();
        }
        super.onDestroy();
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != PICK_FILE || picked == null) return;
        picked.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
        picked = null;
    }

    /** What the page may ask of the phone. See app_start.js. */
    class Phone {
        @JavascriptInterface
        public void setLight(boolean light, String page) {
            runOnUiThread(() -> {
                frame.setBackgroundColor(Color.parseColor(page));
                getWindow().setBackgroundDrawable(new ColorDrawable(Color.parseColor(page))); // behind the bars before Android 15
                int icons = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                getWindow().getDecorView().setSystemUiVisibility(light ? icons : 0);
            });
        }
    }

    private class Pages extends WebViewClient {
        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            Uri address = request.getUrl();
            if ("blob".equals(address.getScheme()) || "data".equals(address.getScheme())) return null; // made by the page itself
            if (HOST.equals(address.getHost())) {
                String name = address.getPath().substring(1);
                if (name.startsWith("net/")) return ask(address.toString().substring(("https://" + HOST + "/net/").length()));
                try {
                    String kind = kind(name);
                    // WebAssembly only loads as it arrives if its label has nothing after it, not even an encoding.
                    boolean text = !kind.equals("application/wasm") && !kind.equals("font/woff2");
                    return new WebResourceResponse(kind, text ? "utf-8" : null, getAssets().open("site/" + name));
                } catch (IOException missing) {
                    // Answered below.
                }
            }
            return empty(404, "Not found");
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            if (HOST.equals(request.getUrl().getHost())) {
                String page = page(request.getUrl());
                if (page.equals("/")) return false;
                view.loadUrl(HOME + "#" + spell(page));
                return true;
            }
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, request.getUrl()));
            } catch (ActivityNotFoundException nothingOpensIt) {
                // Stay on the page.
            }
            return true;
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            // Android stopped the page to free memory. Start it again instead of closing the app.
            frame.removeView(web);
            web.destroy();
            web = null;
            recreate();
            return true;
        }
    }

    /** The app's own name for a page. A link that is touched before preview.js is there to follow it arrives here. */
    private static String page(Uri address) {
        String path = address.getEncodedPath();
        if (path == null || path.isEmpty() || path.equals("/index.html")) path = "/";
        return address.getEncodedQuery() == null ? path : path + "?" + address.getEncodedQuery();
    }

    /** The same as encode() in preview.js. */
    private static String spell(String page) {
        StringBuilder spelled = new StringBuilder();
        for (byte each : page.getBytes(StandardCharsets.UTF_8)) {
            char letter = (char) (each & 0xff);
            boolean plain = letter >= 'A' && letter <= 'Z' || letter >= 'a' && letter <= 'z' || letter >= '0' && letter <= '9';
            spelled.append(plain ? String.valueOf(letter) : String.format("-%02x", each & 0xff));
        }
        return spelled.toString();
    }

    private static WebResourceResponse empty(int code, String reason) {
        return new WebResourceResponse("text/plain", "utf-8", code, reason, Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
    }

    /** What a source answers. phone.py decides what to ask, and whether to ask again later. */
    private WebResourceResponse ask(String address) {
        Uri asked = Uri.parse("https://" + address);
        if (!SOURCES.contains(asked.getHost())) return empty(404, "Not found");
        HttpURLConnection connection = null;
        try {
            synchronized (TURN) {
                long wait = lastAsked + PAUSE - SystemClock.elapsedRealtime();
                if (lastAsked > 0 && wait > 0) Thread.sleep(wait);
                lastAsked = SystemClock.elapsedRealtime();
            }
            connection = (HttpURLConnection) new URL(getString(R.string.sources) + address).openConnection();
            connection.setRequestProperty("User-Agent", WHO);
            connection.setConnectTimeout(PATIENCE);
            connection.setReadTimeout(PATIENCE);
            int code = connection.getResponseCode();
            if (code != 200) return empty(code >= 400 && code < 600 ? code : 502, "Refused");
            ByteArrayOutputStream whole = new ByteArrayOutputStream(); // so that an answer that is cut off is not taken for a whole one
            try (InputStream answer = connection.getInputStream()) {
                byte[] part = new byte[16384];
                for (int size; (size = answer.read(part)) > 0; ) whole.write(part, 0, size);
            }
            return new WebResourceResponse("text/plain", "utf-8", new ByteArrayInputStream(whole.toByteArray()));
        } catch (IOException offline) {
            return empty(504, "No connection");
        } catch (InterruptedException stopped) {
            Thread.currentThread().interrupt();
            return empty(504, "Stopped");
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    /** The browser refuses to run scripts and WebAssembly that are not labelled as such. */
    private static String kind(String name) {
        switch (name.substring(name.lastIndexOf('.') + 1)) {
            case "html": return "text/html";
            case "css": return "text/css";
            case "js": case "mjs": return "text/javascript";
            case "json": return "application/json";
            case "wasm": return "application/wasm";
            case "woff2": return "font/woff2";
            default: return "text/plain";
        }
    }

    /** Lets the tagging page open a video from the phone. */
    private class FilePicker extends WebChromeClient {
        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> answer, FileChooserParams wanted) {
            if (picked != null) picked.onReceiveValue(null);
            picked = answer;
            try {
                startActivityForResult(wanted.createIntent(), PICK_FILE);
            } catch (ActivityNotFoundException noFiles) {
                picked = null;
                return false;
            }
            return true;
        }
    }
}
