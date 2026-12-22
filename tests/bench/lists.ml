let once k =
  List.init 1000000 (fun x -> x) |> List.map (fun x -> x * 2 + k) |> List.filter (fun x -> x mod 3 = 0)
  |> List.fold_left ( + ) 0
let rec times k acc = if k = 0 then acc else times (k - 1) (acc + once k)
let () = Printf.printf "%d\n" (times 2 0)
