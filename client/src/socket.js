import { io } from 'socket.io-client';
import { useConnStore } from './store/useConnStore';

const socket = io('/', {
  autoConnect: true,
  reconnection: true,
  reconnectionDelay: 1000,
  reconnectionAttempts: Infinity,
  reconnectionDelayMax: 5000,
});

const setConnected = (v) => {
  try { useConnStore.getState().setConnected(v); } catch (_) { /* noop */ }
};
socket.on('connect',       () => setConnected(true));
socket.on('disconnect',    () => setConnected(false));
socket.on('connect_error', () => setConnected(false));

// 2026-12-10: 切断が始まった時刻を記録する（レジ画面で切断が1分続いたら大きな案内を出すため）。
// 一度もつながっていない画面には connect_error だけが来るので、それも切断の始まりとして数える
const markConnection = (v) => {
  try { useConnStore.getState().markConnection(v); } catch { /* noop */ }
};
socket.on('connect',       () => markConnection(true));
socket.on('disconnect',    () => markConnection(false));
socket.on('connect_error', () => markConnection(false));

export default socket;
