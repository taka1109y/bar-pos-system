// 即会計でカートへ入れる単価＝商品カードに表示している価格（2026-12-04 追加）。
// MenuGrid の StaffMenuItem と同じ取り方: 価格ストア（usePriceStore。socket の prices:updated / prices:sync と
// 再接続時の取り直しで随時更新）の current_price を優先し、ストアに無い商品（フード・裏メニュー等。
// /api/prices はドリンクの客向け商品のみ）は商品データ（['menu-staff']）の値へフォールバックする。
// 商品データは価格が動いても更新されないため、それだけを使うと暴落中でも通常価格で請求していた（重大①）。
// prices: usePriceStore の prices（{ [id]: { current_price, ... } }）、item: 商品データ（menu-staff の1件）。
export function livePriceOf(prices, item) {
  const live = item ? prices?.[item.id]?.current_price : undefined;
  return Math.round(live ?? item?.current_price ?? item?.base_price ?? 0);
}
