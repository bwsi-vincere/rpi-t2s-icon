import tkinter as tk
import threading
import queue
import json
import difflib
import pyaudio
from vosk import Model, KaldiRecognizer

# --- CONFIGURATION ---
MODEL_PATH = "model"  # The folder containing your downloaded Vosk model
SAMPLE_RATE = 16000
CHUNK_SIZE = 4000

# Map core keywords to native text emojis
ICON_MAP = {
    "water": "💧",
    "drink": "🥤",
    "eat": "🍽️",
    "food": "🍎",
    "car": "🚗",
    "dog": "🐶",
    "sleep": "😴",
    "bed": "🛏️",
    "happy": "😃",
    "sad": "😢",
    "help": "🆘",
    "toilet": "🚽",
    "home": "🏠",
    "one": "1️⃣",
}
AVAILABLE_KEYWORDS = list(ICON_MAP.keys())

class VisualAidApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Speech-to-Icon Visual Aid")
        self.root.geometry("800x480") # Fits the official Raspberry Pi Touch Display
        self.root.configure(bg="#2E3440")
        
        # UI Elements
        self.icon_label = tk.Label(root, text="🗣️", font=("Noto Color Emoji", 120), bg="#2E3440")
        self.icon_label.pack(expand=True)
        
        self.text_label = tk.Label(root, text="Loading Speech Engine...", font=("Arial", 28, "bold"), fg="white", bg="#2E3440", wraplength=700)
        self.text_label.pack(pady=40)
        
        self.message_queue = queue.Queue()
        self.running = True
        
        # Start Vosk processing in a background thread
        self.stt_thread = threading.Thread(target=self.recognize_speech)
        self.stt_thread.daemon = True
        self.stt_thread.start()
        
        # Start a loop to check for new words from the thread
        self.root.after(100, self.process_queue)
        
    def process_queue(self):
        """Checks the queue for new transcribed text and updates the UI."""
        try:
            while not self.message_queue.empty():
                text = self.message_queue.get_nowait()
                self.update_ui(text)
        except queue.Empty:
            pass
        self.root.after(100, self.process_queue) # Run again in 100ms
        
    def update_ui(self, text):
        """Changes the text and fuzzy-matches an icon."""
        self.text_label.config(text=text.capitalize())
        
        # Split the spoken sentence into individual words
        words = text.lower().split()
        
        matched_emoji = None
        for word in words:
            # Fuzzy match word against our dictionary (70% similarity threshold)
            matches = difflib.get_close_matches(word, AVAILABLE_KEYWORDS, n=1, cutoff=0.7)
            if matches:
                matched_emoji = ICON_MAP[matches[0]]
                break # Stop at the first keyword found in the sentence
                
        if matched_emoji:
            self.icon_label.config(text=matched_emoji)

    def recognize_speech(self):
        """Background loop handling the microphone and Vosk."""
        try:
            model = Model(MODEL_PATH)
            recognizer = KaldiRecognizer(model, SAMPLE_RATE)
        except Exception as e:
            self.message_queue.put("Model not found. Check 'model' folder.")
            return
            
        p = pyaudio.PyAudio()
        try:
            stream = p.open(format=pyaudio.paInt16,
                            channels=1,
                            rate=SAMPLE_RATE,
                            input=True,
                            frames_per_buffer=CHUNK_SIZE)
        except Exception as e:
            self.message_queue.put("Microphone Error. Check USB mic.")
            return
            
        self.message_queue.put("Listening... Start speaking!")
        
        # Continuous listening loop
        while self.running:
            try:
                data = stream.read(CHUNK_SIZE, exception_on_overflow=False)
                # When a full phrase is captured
                if recognizer.AcceptWaveform(data):
                    result = json.loads(recognizer.Result())
                    recognized_text = result.get("text", "")
                    if recognized_text:
                        self.message_queue.put(recognized_text)
            except Exception as e:
                print("Audio stream error:", e)
                break
                
        # Cleanup
        stream.stop_stream()
        stream.close()
        p.terminate()

if __name__ == "__main__":
    root = tk.Tk()
    app = VisualAidApp(root)
    root.mainloop()