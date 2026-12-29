using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using UnityEngine;

// Called from the staging copy of UnityMain.Awake. No synthetic scene changes.
public sealed class Replay : MonoBehaviour
{
    static readonly Dictionary<int, HashSet<KeyCode>> keys = new Dictionary<int, HashSet<KeyCode>>();
    static readonly HashSet<int> shots = new HashSet<int>();
    // Unity reports frame 1 at the first end-of-frame. The gate numbers it 0.
    static int Frame { get { return Time.frameCount - 1; } }
    static string Root { get { return Path.GetDirectoryName(Application.dataPath); } }
    // Hold the locale fixed to match the English Radical gate. Keep the host value in the log.
    public static SystemLanguage Language() { return SystemLanguage.English; }
    public static void IgnoreFlag(bool value) { }
    public static void Resolution(int w, int h, bool fullscreen) { }
    public static string Saves() { return Path.Combine(Root, "saves"); }
    public static string[] Pads() { return new string[0]; }
    public static bool Key(KeyCode key)
    {
        HashSet<KeyCode> down;
        return keys.TryGetValue(Frame, out down) && down.Contains(key);
    }
    public static void Init()
    {
        if (!string.Equals(Environment.GetEnvironmentVariable("ORACLE_RUN"), Path.GetFullPath(Root),
                           StringComparison.OrdinalIgnoreCase) ||
            Application.companyName != "OracleSandbox" || Application.productName != "T2DOracleLevel1Sandbox")
            throw new InvalidOperationException("requires sandboxed player");
        // This namespace belongs exclusively to the serial level1 oracle.
        PlayerPrefs.DeleteAll();
        PlayerPrefs.Save();
        Debug.Log("ORACLE language host=" + Application.systemLanguage + " replay=" + Language());
        Application.runInBackground = true;
        Time.captureFramerate = 60;
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = -1;
        AudioListener.volume = 0;
        foreach (string line in File.ReadAllLines(Path.Combine(Root, "keys.txt")))
        {
            string[] parts = line.Split(' ');
            int frame = int.Parse(parts[0]);
            if (!keys.ContainsKey(frame)) keys.Add(frame, new HashSet<KeyCode>());
            keys[frame].Add((KeyCode)Enum.Parse(typeof(KeyCode), parts[1]));
        }
        foreach (string s in File.ReadAllLines(Path.Combine(Root, "shots.txt"))) shots.Add(int.Parse(s));
        Debug.Log("ORACLE init " + Time.frameCount + " " + Application.unityVersion + " " + Saves());
        new GameObject("Replay").AddComponent<Replay>();
    }

    static void Capture(string name, RenderTexture source)
    {
        var old = RenderTexture.active;
        RenderTexture.active = source;
        int w = source ? source.width : Screen.width;
        int h = source ? source.height : Screen.height;
        var tex = new Texture2D(w, h, TextureFormat.RGB24, false);
        tex.ReadPixels(new Rect(0,0,w,h), 0, 0);
        tex.Apply();
        File.WriteAllBytes(Path.Combine(Root, "shot-" + Frame + "-" + name + ".png"), tex.EncodeToPNG());
        Destroy(tex);
        RenderTexture.active = old;
    }

    int fixedSteps;
    void FixedUpdate() { fixedSteps++; }

    IEnumerator Start()
    {
        var game = Type.GetType("com.bitmapbureau.terminator.game.Game, Assembly-CSharp", true);
        var main = Type.GetType("com.bitmapbureau.terminator.Main, Assembly-CSharp", true);
        var flags = BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public;
        var fields = new List<FieldInfo>();
        fields.Add(main.GetField("ticks", flags));
        foreach (string field in new[] { "mode", "difficulty", "levelNumber", "state", "paused", "timeRemaining" })
            fields.Add(game.GetField(field, flags));
        var eof = new WaitForEndOfFrame();
        using (var trace = new StreamWriter(Path.Combine(Root, "unity.tsv")))
        {
            trace.WriteLine("frame\tfixed\tticks\tmode\tdifficulty\tlevelNumber\tstate\tpaused\ttimeRemaining");
            trace.AutoFlush = true;
            while (true)
            {
                yield return eof;
                int frame = Frame;
                trace.Write(frame + "\t" + fixedSteps);
                foreach (var field in fields) trace.Write("\t" + field.GetValue(null));
                trace.WriteLine();
                fixedSteps = 0;
                if (shots.Contains(frame))
                {
                    Debug.Log("ORACLE checkpoint " + frame);
                    Capture("backbuffer", null);
                    foreach (Camera cam in Camera.allCameras)
                        if (cam.name == "RenderCamera" && cam.targetTexture)
                            Capture("rt-RenderCamera", cam.targetTexture);
                }
                if (frame >= 3099)
                {
                    Debug.Log("ORACLE complete " + frame);
                    Application.Quit();
                    yield break;
                }
            }
        }
    }
}
