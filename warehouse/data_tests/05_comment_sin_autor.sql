-- prueba: comment_sin_autor
-- capa: bronze
-- tabla: bronze.youtube_comment
-- severidad: bloquea
-- busca: mensajes de comentarios que traen algún campo del autor (nombre, canal, URL o foto).
-- si_falla: no se actualiza gold en esta corrida y la corrida queda con estado fallo. Hay que corregir comments_producer y borrar esas filas de bronze antes de seguir.
-- por_que: el diseño nunca guarda ni publica datos del autor (política de YouTube y privacidad). El producer arma el mensaje con una lista blanca de campos; si un campo del autor aparece aquí, esa garantía se rompió.
SELECT id, landing_file, byte_end
FROM bronze.youtube_comment
WHERE raw_line ~ '"author(DisplayName|ChannelId|ChannelUrl|ProfileImageUrl)"'
ORDER BY id;
