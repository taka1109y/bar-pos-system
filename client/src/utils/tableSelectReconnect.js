// 2026-12-10: お客様向けの卓選択画面（/table）が、つながり直したときに最新へ戻るための処理。
// 予備機へ切り替わったあとはサーバ側の接続が新しくなり、卓のルームの購読が消えているので購読し直す。
// あわせて、切断中に変わった卓の空き・使用中と、入口のガードの開店状態（system-settings）を読み直す。
// テスト: node --test client/src/utils/tableSelectReconnect.test.js
export function refreshTableSelect(socket, queryClient) {
  // 卓一覧がまだ読み込めていなければ購読はしない（読み直しが済めば、画面の既存の処理が購読する）
  const tables = queryClient.getQueryData(['tables']) ?? [];
  tables.forEach((t) => socket.emit('client:subscribe_table', { tableId: t.id }));
  queryClient.invalidateQueries({ queryKey: ['tables'] });
  queryClient.invalidateQueries({ queryKey: ['system-settings'] });
}
