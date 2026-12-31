// Uses the app from build.py on an Android emulator the way a person would, and stops at the first thing that is wrong.
//     node tests/phone/drive.mjs FOLDER        with build.py answering on port 8765, and one emulator running

import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const APP = "app.nrlmatchprep";
const OLDEST_WEBVIEW = 123; // as in MainActivity.java
const folder = process.argv[2];
const adb = (...words) => execFileSync("adb", words, { maxBuffer: 1e9 }).toString().trim();
const shell = (...words) => adb("shell", ...words);
const wait = (time) => new Promise((done) => { setTimeout(done, time); });
let shots = 0;
const picture = (name) => writeFileSync(`${folder}/${++shots}-${name}.png`, execFileSync("adb", ["exec-out", "screencap", "-p"], { maxBuffer: 1e9 }));

async function until(what, test, patience = 60000) {
  const start = Date.now();
  while (Date.now() - start < patience) {
    const found = await Promise.resolve().then(test).catch(() => null);
    if (found) { console.log(`ok  ${what} (${((Date.now() - start) / 1000).toFixed(1)} s)`); return found; }
    await wait(250);
  }
  picture("failed");
  throw new Error(`Not so after ${patience / 1000} s: ${what}`);
}

// Runs a script in the app's page. The test build lets a computer do this, and the real one does not.
async function inPage(script, patience = 10000) {
  const process = shell("pidof", APP).split(" ")[0];
  adb("forward", "tcp:9222", `localabstract:webview_devtools_remote_${process}`);
  const pages = await (await fetch("http://127.0.0.1:9222/json")).json();
  const socket = new WebSocket(pages.find((page) => page.type === "page").webSocketDebuggerUrl);
  try {
    return await new Promise((done, failed) => {
      setTimeout(() => failed(new Error("no answer")), patience);
      socket.onerror = failed;
      socket.onopen = () => socket.send(JSON.stringify({ id: 1, method: "Runtime.evaluate", params: { expression: script, awaitPromise: true, returnByValue: true } }));
      socket.onmessage = ({ data }) => {
        const answer = JSON.parse(data);
        if (answer.id === 1) answer.result.exceptionDetails ? failed(new Error(answer.result.exceptionDetails.text)) : done(answer.result.result.value);
      };
    });
  } finally { socket.close(); }
}
const says = (words) => inPage(`document.body.innerText.includes(${JSON.stringify(words)})`);
const press = (words) => inPage(`(() => { const found = [...document.querySelectorAll("a, button")].find((each) => each.offsetParent !== null || getComputedStyle(each).position === "fixed" ? each.textContent.includes(${JSON.stringify(words)}) : false); found?.click(); return Boolean(found); })()`);
const open = () => shell("am", "start", "-W", "-n", `${APP}/.MainActivity`);
const close = () => shell("am", "force-stop", APP);
const internet = (on) => { for (const kind of ["wifi", "data"]) shell("svc", kind, on ? "enable" : "disable"); };

try {
  adb("install", "-r", `${folder}/test.apk`);
  shell("logcat", "-c");
  const version = Number(shell("dumpsys", "webviewupdate").match(/Current WebView package[^\n]*?, (\d+)\./)?.[1]);
  console.log(`Android ${shell("getprop", "ro.build.version.release")}, WebView ${version}`);
  console.log(open());

  if (version < OLDEST_WEBVIEW) {
    await wait(3000);
    picture("old-web-viewer");
    shell("uiautomator", "dump", "/sdcard/screen.xml");
    if (!shell("cat", "/sdcard/screen.xml").includes("too old to show the app")) throw new Error("The app does not ask for a newer web viewer");
    console.log("ok  asks for a newer web viewer");
  } else {
    await until("the first page opens", () => says("Storm"));
    picture("first-page");
    await until("a team can be picked", () => press("Storm"));
    await until("its page opens", () => inPage(`location.hash.includes("MEL")`));
    picture("team");
    await until("the update finds the match that was played", () => says("1 new or corrected result"), 180000);
    picture("found");
    await inPage("window.before = true");
    await until("the button is pressed", () => press("1 new or corrected result"));
    await until("the page loads again", () => inPage("!window.before && document.readyState === 'complete'"));
    await until("the app says when it checked", () => says("Last checked with NRL.com"));
    await inPage(`document.querySelector('a[href^="/season"], a[href^="/draw"]').click()`);
    await until("a page made by Python opens", async () => {
      await inPage(`(() => { if (!window.asked) { window.asked = true; const link = document.createElement("a"); link.href = "/leaderboards?season=2026&by=teams"; document.body.append(link); link.click(); link.remove(); } })()`);
      return inPage(`document.title.includes("leaderboard")`);
    }, 120000);
    picture("python");
    shell("input", "keyevent", "KEYCODE_BACK");
    await until("the back button goes back", () => inPage(`!document.title.includes("leaderboard")`));
    await inPage(`document.querySelector("[data-theme-switch]").click()`);
    await wait(1000);
    picture("light");

    internet(false);
    close();
    open();
    await until("it opens again without the internet, on the same team", () => inPage(`location.hash.includes("MEL")`));
    await until("in light mode, as it was left", () => inPage(`document.documentElement.dataset.theme === "light"`));
    await until("the new result is still there", () => inPage(`(async () => Object.keys(await window.phone.pages()).length > 5)()`));
    await inPage(`localStorage.removeItem("askAfter")`);
    await until("a check can be asked for", () => press("Check now"));
    await until("it says that it has no connection", () => says("Couldn't reach NRL.com"), 90000);
    picture("offline");
    internet(true);

    shell("settings", "put", "system", "accelerometer_rotation", "0");
    shell("settings", "put", "system", "user_rotation", "1");
    await wait(2000);
    picture("sideways");
    await until("turning the phone keeps the page", () => inPage(`location.hash.includes("MEL")`));
    shell("settings", "put", "system", "user_rotation", "0");
  }
  if (shell("logcat", "-d", "-b", "crash").includes(APP)) throw new Error("The app crashed");
  console.log("All well");
} catch (problem) {
  console.log(String(problem));
  console.log("page", await inPage(`JSON.stringify({ title: document.title, at: location.hash, says: [...document.querySelectorAll("[role=status]")].map((each) => each.innerText), start: document.body.innerText.slice(0, 300) })`).catch(String));
  console.log("Python", await inPage(`new Promise((done) => { const heard = []; const worker = new Worker(window.phone.worker, { type: "module" });
    worker.onerror = (error) => heard.push("error " + error.message); worker.onmessage = ({ data }) => { heard.push(JSON.stringify(data).slice(0, 900)); if (data.ready || data.failed) done(heard.slice(-3)); }; setTimeout(() => done(heard.slice(-3)), 60000); })`, 70000).then(JSON.stringify, String));
  console.log(shell("logcat", "-d", "AndroidRuntime:E", "chromium:I", "lowmemorykiller:I", "ActivityManager:W", "DEBUG:I", "*:S").split("\n").slice(-60).join("\n"));
  process.exitCode = 1;
}
