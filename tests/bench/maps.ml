module M = Map.Make (Int)
let rec count i n m =
  if i = n then m
  else
    let k = i * 7919 mod 1000 in
    count (i + 1) n (M.add k ((try M.find k m with Not_found -> 0) + 1) m)
let () =
  let m = count 0 1000000 M.empty in
  Printf.printf "%d %d\n" (M.cardinal m) (M.find 7 m)
