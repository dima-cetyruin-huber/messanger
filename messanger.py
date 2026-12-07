import json
import socket
import threading
import time
import tkinter as tk
from tkinter import scrolledtext, messagebox

HOST_DEFAULT = "127.0.0.1"
PORT_DEFAULT = 5000

# ---------------- Сервер ----------------

class ChatServer:
    def __init__(self, port):
        self.port = port
        self.running = False
        self.clients = {}          # conn -> nick
        self.alive = {}            # nick -> last_seen
        self.lock = threading.Lock()
        self.tcp_sock = None
        self.udp_sock = None

    def start(self):
        self.tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.tcp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.tcp_sock.bind(("0.0.0.0", self.port))
        self.tcp_sock.listen(10)

        self.udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp_sock.bind(("0.0.0.0", self.port))

        self.running = True
        threading.Thread(target=self._tcp_loop, daemon=True).start()
        threading.Thread(target=self._udp_loop, daemon=True).start()
        threading.Thread(target=self._alive_cleaner, daemon=True).start()

    def stop(self):
        self.running = False
        with self.lock:
            for c in list(self.clients):
                try:
                    c.close()
                except OSError:
                    pass
            self.clients.clear()
        try:
            self.tcp_sock.close()
        except OSError:
            pass
        try:
            self.udp_sock.close()
        except OSError:
            pass

    def _tcp_loop(self):
        while self.running:
            try:
                conn, addr = self.tcp_sock.accept()
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn, addr), daemon=True).start()

    def _handle_client(self, conn, addr):
        nick = f"guest_{addr[1]}"
        try:
            conn.sendall(f"OK:{nick}".encode())
            data = conn.recv(1024).decode()
            if data and data.startswith("NICK:"):
                nick = data[5:].strip() or nick
        except OSError:
            conn.close()
            return
        with self.lock:
            self.clients[conn] = nick
            self.alive[nick] = time.time()
        self._broadcast(f"Система: {nick} подключился.")
        try:
            while self.running:
                data = conn.recv(1024)
                if not data:
                    break
                msg = data.decode().strip()
                self._broadcast(f"{nick}: {msg}")
        except OSError:
            pass
        finally:
            with self.lock:
                self.clients.pop(conn, None)
            try:
                conn.close()
            except OSError:
                pass
            self._broadcast(f"Система: {nick} отключился.")

    def _udp_loop(self):
        while self.running:
            try:
                data, addr = self.udp_sock.recvfrom(1024)
            except OSError:
                break
            text = data.decode().strip()
            if text.startswith("ALIVE:"):
                nick = text[6:].strip()
                with self.lock:
                    self.alive[nick] = time.time()
            elif text == "/ping":
                self.udp_sock.sendto(b"PONG", addr)
            elif text == "/online":
                with self.lock:
                    nicks = ", ".join(sorted(self.alive.keys()))
                self.udp_sock.sendto(f"ONLINE:{nicks}".encode(), addr)

    def _handle_ping(self, addr):
        start = time.time()
        self.udp_sock.sendto(b"PONG", addr)
        # время считает клиент по своему start, сервер просто отвечает

    def _alive_cleaner(self):
        while self.running:
            time.sleep(5)
            with self.lock:
                now = time.time()
                dead = [n for n, t in self.alive.items() if now - t > 12]
                for n in dead:
                    del self.alive[n]

    def _broadcast(self, text):
        with self.lock:
            dead = []
            for conn in list(self.clients):
                try:
                    conn.sendall(text.encode())
                except OSError:
                    dead.append(conn)
            for c in dead:
                self.clients.pop(c, None)

    def online_list(self):
        with self.lock:
            return sorted(self.alive.keys())


# ---------------- Клиент ----------------

class ClientApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Мессенджер (не макс)")
        self.tcp = None
        self.udp = None
        self.nick = ""
        self.server = None
        self.connected = False

        # --- поля подключения ---
        top = tk.Frame(root)
        top.pack(padx=8, pady=6, fill="x")

        tk.Label(top, text="Ник:").grid(row=0, column=0, sticky="w")
        self.nick_entry = tk.Entry(top, width=14)
        self.nick_entry.grid(row=0, column=1, padx=4)
        self.nick_entry.insert(0, "")

        tk.Label(top, text="IP:").grid(row=0, column=2, sticky="w")
        self.ip_entry = tk.Entry(top, width=12)
        self.ip_entry.grid(row=0, column=3, padx=4)
        self.ip_entry.insert(0, HOST_DEFAULT)

        tk.Label(top, text="Порт:").grid(row=0, column=4, sticky="w")
        self.port_entry = tk.Entry(top, width=7)
        self.port_entry.grid(row=0, column=5, padx=4)
        self.port_entry.insert(0, str(PORT_DEFAULT))

        self.connect_btn = tk.Button(top, text="Подключиться", command=self.connect)
        self.connect_btn.grid(row=0, column=6, padx=4)
        self.disconnect_btn = tk.Button(top, text="Отключиться", command=self.disconnect, state="disabled")
        self.disconnect_btn.grid(row=0, column=7, padx=4)

        # --- серверная часть ---
        srv = tk.Frame(root)
        srv.pack(padx=8, pady=4, fill="x")
        tk.Label(srv, text="Создать чат — порт:").pack(side="left")
        self.server_port = tk.Entry(srv, width=7)
        self.server_port.pack(side="left", padx=4)
        self.server_port.insert(0, str(PORT_DEFAULT))
        self.start_btn = tk.Button(srv, text="Запустить сервер", command=self.start_server)
        self.start_btn.pack(side="left", padx=4)
        self.stop_btn = tk.Button(srv, text="Остановить", command=self.stop_server, state="disabled")
        self.stop_btn.pack(side="left", padx=4)

        self.status = tk.Label(root, text="Статус: не подключён", fg="red")
        self.status.pack(padx=8, pady=2, anchor="w")

        # --- сообщения ---
        self.chat = scrolledtext.ScrolledText(root, width=70, height=20, state="disabled")
        self.chat.pack(padx=8, pady=4)

        # --- онлайн ---
        online = tk.Frame(root)
        online.pack(padx=8, pady=2, fill="x")
        tk.Label(online, text="Онлайн:").pack(side="left")
        self.online_var = tk.StringVar(value="—")
        tk.Label(online, textvariable=self.online_var, fg="blue").pack(side="left", padx=6)

        # --- ввод ---
        bottom = tk.Frame(root)
        bottom.pack(padx=8, pady=6, fill="x")
        self.msg_entry = tk.Entry(bottom, width=55)
        self.msg_entry.pack(side="left", padx=4)
        self.msg_entry.bind("<Return>", lambda e: self.send())
        tk.Button(bottom, text="Отправить", command=self.send).pack(side="left", padx=4)

        self.running = True
        threading.Thread(target=self._receiver, daemon=True).start()
        threading.Thread(target=self._alive_sender, daemon=True).start()
        threading.Thread(target=self._online_updater, daemon=True).start()

    # --- сервер из GUI ---
    def start_server(self):
        try:
            port = int(self.server_port.get())
        except ValueError:
            messagebox.showerror("Ошибка", "Порт должен быть числом")
            return
        self.server = ChatServer(port)
        try:
            self.server.start()
        except OSError as e:
            messagebox.showerror("Ошибка", f"Не удалось запустить сервер: {e}")
            self.server = None
            return
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self._append(f"Система: сервер запущен на порту {port}")

    def stop_server(self):
        if self.server:
            self.server.stop()
            self.server = None
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self._append("Система: сервер остановлен.")

    # --- подключение ---
    def connect(self):
        nick = self.nick_entry.get().strip()
        ip = self.ip_entry.get().strip()
        try:
            port = int(self.port_entry.get())
        except ValueError:
            messagebox.showerror("Ошибка", "Порт должен быть числом")
            return
        if not nick:
            messagebox.showerror("Ошибка", "Введите ник")
            return
        self.nick = nick
        try:
            self.tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.tcp.connect((ip, port))
            self.tcp.sendall(f"NICK:{nick}".encode())
            ans = self.tcp.recv(1024).decode()
            if not ans.startswith("OK:"):
                raise OSError("Сервер отказал в подключении")
            self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.connected = True
            self.connect_btn.config(state="disabled")
            self.disconnect_btn.config(state="normal")
            self.status.config(text=f"Статус: подключён к {ip}:{port}", fg="green")
            self._append(f"Система: подключились как {nick}.")
        except OSError as e:
            messagebox.showerror("Ошибка", f"Не удалось подключиться: {e}")
            self._safe_close()

    def disconnect(self):
        self.connected = False
        try:
            if self.tcp:
                self.tcp.close()
        except OSError:
            pass
        self._safe_close()
        self.connect_btn.config(state="normal")
        self.disconnect_btn.config(state="disabled")
        self.status.config(text="Статус: отключён", fg="red")
        self._append("Система: отключились.")

    def _safe_close(self):
        try:
            if self.tcp:
                self.tcp.close()
        except OSError:
            pass
        try:
            if self.udp:
                self.udp.close()
        except OSError:
            pass
        self.tcp = None
        self.udp = None

    # --- отправка ---
    def send(self):
        if not self.connected or not self.tcp:
            messagebox.showwarning("Внимание", "Сначала подключитесь к серверу")
            return
        text = self.msg_entry.get().strip()
        if not text:
            return

        if text == "/ping":
            self._do_ping()
            self.msg_entry.delete(0, "end")
            return

        if text == "/online":
            self._do_online()
            self.msg_entry.delete(0, "end")
            return

        try:
            self.tcp.sendall(text.encode())
        except OSError as e:
            messagebox.showerror("Ошибка", f"Не удалось отправить: {e}")
            self.disconnect()
            return
        self.msg_entry.delete(0, "end")

    # --- приём входящих (не блокирует GUI) ---
    def _receiver(self):
        while self.running:
            if not self.connected or not self.tcp:
                time.sleep(0.3)
                continue
            try:
                data = self.tcp.recv(1024)
                if not data:
                    self._append("Система: соединение потеряно.")
                    self.connected = False
                    break
                self._append(data.decode())
            except OSError:
                self._append("Система: соединение потеряно.")
                self.connected = False
                break

    # --- UDP: /ping и ALIVE ---
    def _alive_sender(self):
        while self.running:
            if self.connected and self.udp:
                try:
                    self.udp.sendto(f"ALIVE:{self.nick}".encode(), (self.ip_entry.get().strip(), int(self.port_entry.get())))
                except OSError:
                    pass
            time.sleep(5)

    def _do_ping(self):
        ip = self.ip_entry.get().strip()
        try:
            port = int(self.port_entry.get())
        except ValueError:
            self._append("Система: неверный порт для /ping.")
            return
        if not self.udp:
            self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            start = time.time()
            self.udp.sendto(b"/ping", (ip, port))
            self.udp.settimeout(2.0)
            data, _ = self.udp.recvfrom(1024)
            elapsed = (time.time() - start) * 1000
            if data == b"PONG":
                self._append(f"Система: Ответ получен. Пинг: {elapsed:.0f} мс.")
            else:
                self._append("Система: неожиданный ответ на /ping.")
        except socket.timeout:
            self._append("Система: нет ответа на /ping (таймаут).")
        except OSError as e:
            self._append(f"Система: ошибка /ping — {e}.")
        finally:
            self.udp.settimeout(None)

    def _do_online(self):
        ip = self.ip_entry.get().strip()
        try:
            port = int(self.port_entry.get())
        except ValueError:
            self._append("Система: неверный порт для /online.")
            return
        if not self.udp:
            self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.udp.sendto(b"/online", (ip, port))
            self.udp.settimeout(2.0)
            data, _ = self.udp.recvfrom(4096)
            if data.startswith(b"ONLINE:"):
                nicks = data[7:].decode().strip()
                if nicks:
                    self._append(f"Система: в сети — {nicks}.")
                else:
                    self._append("Система: в сети никого нет.")
            else:
                self._append("Система: неожиданный ответ на /online.")
        except socket.timeout:
            self._append("Система: нет ответа на /online (таймаут).")
        except OSError as e:
            self._append(f"Система: ошибка /online — {e}.")
        finally:
            self.udp.settimeout(None)

    def _online_updater(self):
        while self.running:
            if self.server:
                online = self.server.online_list()
                self.online_var.set(", ".join(online) if online else "—")
            time.sleep(2)

    def _append(self, text):
        def _do():
            self.chat.config(state="normal")
            self.chat.insert("end", text + "\n")
            self.chat.see("end")
            self.chat.config(state="disabled")
        if threading.current_thread() is not threading.main_thread():
            self.root.after(0, _do)
        else:
            _do()


if __name__ == "__main__":
    root = tk.Tk()
    app = ClientApp(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (setattr(app, "running", False), root.destroy()))
    root.mainloop()