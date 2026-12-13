# Separate Before Serializing Shared State

並行に動く複数の actor が同じファイル・branch・key・オブジェクトに書き込みうるときは、まず、本当に 1 つの共有オブジェクトが要るのか、それとも独立した事実をそれぞれ出しているだけなのかを問う。既定では、actor ごとに専用のファイル・key・branch・state ディレクトリを与え、読む場所でだけ合わせる。2 つの worker が 1 つの `state.json` にそれぞれのフィールドを書くのも、共有された mutation である。

書き込み先が 1 つであることが本当の不変条件であるときに限り、アクセスを構造で直列化する（lockfile、単一の writer、順番に進むフェーズ、compare-and-swap）。指示文は並行制御にならない。「lock が要る」は、まず確かめるべき兆候である。
