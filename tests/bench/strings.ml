let () =
  let text = String.concat "\n" (List.init 200000 (fun i -> string_of_int (i * 7))) in
  let total = List.fold_left (fun a s -> a + int_of_string s) 0 (String.split_on_char '\n' text) in
  Printf.printf "%d\n" total
